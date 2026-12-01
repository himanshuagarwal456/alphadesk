"""Realized factor attribution and GET /v1/portfolios/current/factor-attribution
(Batch 3, §16) on fixture prices.

No test touches the network: prices come from fixtures
(ALPHADESK_FACTOR_PRICE_SOURCE=fixture) and the live downloader is patched to
fail loudly.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices, risk_model as risk_models
from tradingagents.factor_intelligence.active_risk import (
    US_LARGE_CAP_PROXY_DISCLOSURE,
    UnknownBenchmarkError,
    benchmark,
)
from tradingagents.factor_intelligence.attribution import (
    ATTRIBUTION_LABEL,
    FIXED_EXPOSURES_ATTRIBUTION_DISCLOSURE,
    HELD_WEIGHTS_DISCLOSURE,
    AttributionPeriodError,
    DatedSnapshot,
    carino_scales,
    portfolio_factor_attribution,
    resolve_period,
    snapshot_schedule,
)
from tradingagents.factor_intelligence.factor_returns import fixture_universe_exposures
from tradingagents.factor_intelligence.portfolio_risk import model_book
from tradingagents.factor_intelligence.service import FactorIntelligenceService
from tradingagents.factor_intelligence.universe import ESTIMATION_UNIVERSE
from tradingagents.persistence.session import SessionFactory, create_engine_from_url
from tradingagents.portfolio.schemas import Portfolio, Position

pytestmark = pytest.mark.server

BOOK_DATE = "2026-11-27"  # a Friday; the fixture version's data cutoff
EXACT = 1e-10
OUTSIDERS = {"SPY": "etf", "ACMEX": "stock", "NEWIPO": "stock"}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


@pytest.fixture(scope="module")
def stored(tmp_path_factory):
    """The fixture risk version for BOOK_DATE, a returns loader over every
    candidate holding's fixture returns, and those returns by version date."""
    mp = pytest.MonkeyPatch()
    mp.setenv(prices.PRICE_SOURCE_ENV, "fixture")
    path = tmp_path_factory.mktemp("attribution") / "stored.db"
    factory = SessionFactory(create_engine_from_url(f"sqlite:///{path}"))
    factory.create_all()
    with factory.session_scope() as session:
        svc = FactorIntelligenceService(session, workspace_id="ws")
        version = svc.ensure_risk_model(BOOK_DATE)
        model = svc.load_risk_model(version.id or "")
    factory.engine.dispose()
    mp.undo()

    dates = [str(d) for d in model.factor_returns.index]
    everything = prices.load_holding_returns(
        [*ESTIMATION_UNIVERSE, *OUTSIDERS], dates=dates, price_source="fixture", as_of=BOOK_DATE
    )

    def load_returns(symbols, *, dates, price_source, as_of):
        assert price_source == "fixture" and as_of == BOOK_DATE
        symbols = list(symbols)
        return dataclasses.replace(
            everything,
            returns=everything.returns.reindex(columns=symbols),
            symbol_source={s: everything.symbol_source[s] for s in symbols},
            observations={s: everything.observations[s] for s in symbols},
        )

    raw = everything.returns.copy()
    raw.index = dates
    universe = fixture_universe_exposures(as_of=BOOK_DATE)
    return model, universe, load_returns, raw


def _book(as_of: str, positions: list[tuple[str, float, float]], cash: float = 0.0) -> Portfolio:
    return Portfolio(
        as_of=as_of,
        cash=cash,
        positions=[
            Position(symbol=s, quantity=q, current_price=p, asset_type=OUTSIDERS.get(s, "stock"))
            for s, q, p in positions
        ],
    )


def _weights(p: Portfolio) -> dict[str, float]:
    nav = sum(pos.market_value for pos in p.open_positions) + p.cash
    return {pos.symbol: pos.market_value / nav for pos in p.open_positions}


def _compounded(raw, days, weights_by_day) -> float:
    """Π(1 + Σ w_i r_i) - 1 from the raw returns, a missing return as 0."""
    growth = 1.0
    for d, w in zip(days, weights_by_day, strict=True):
        r = raw.loc[d].reindex(list(w)).fillna(0.0).to_numpy()
        growth *= 1.0 + float(r @ np.array(list(w.values())))
    return growth - 1.0


def _window(model) -> list[str]:
    return [str(d) for d in model.factor_returns.index]


def _attribute(stored, snapshots, period, benchmark_id="us-large-cap-proxy-50"):
    model, universe, load_returns, _ = stored
    return portfolio_factor_attribution(
        snapshots,
        model,
        period,
        workspace_id="ws",
        portfolio_id="current",
        benchmark_id=benchmark_id,
        universe=universe,
        load_returns=load_returns,
    )


def _reconciles(totals) -> None:
    factor_sum = sum(f.contribution for f in totals.factors)
    assert factor_sum == pytest.approx(totals.factor_total, abs=1e-15)
    assert totals.explained == pytest.approx(totals.factor_total + totals.specific, abs=1e-15)
    assert abs(factor_sum + totals.specific + totals.residual - totals.realized) <= EXACT
    assert abs(totals.reconciliation_residual) <= EXACT


# --------------------------------------------------------------------------
# The period resolver


def test_named_periods_count_back_from_the_data_cutoff(stored) -> None:
    model = stored[0]
    window = _window(model)
    cutoff = model.version.data_cutoff
    assert cutoff == BOOK_DATE == window[-1]

    mtd = resolve_period(window, anchor=cutoff)
    assert mtd.kind == "mtd" and mtd.start_date == "2026-11-01" and mtd.end_date == cutoff
    assert mtd.days == [d for d in window if "2026-11-01" <= d <= cutoff]
    assert mtd.days[0] == "2026-11-02" and mtd.days[-1] == cutoff

    qtd = resolve_period(window, anchor=cutoff, period="qtd")
    assert qtd.start_date == "2026-10-01" and qtd.days[0] == "2026-10-01"
    ytd = resolve_period(window, anchor=cutoff, period="ytd")
    assert ytd.start_date == "2026-01-01" and ytd.days[0] == "2026-01-01"
    assert len(mtd.days) < len(qtd.days) < len(ytd.days)
    assert ytd.window_first_date == window[0] and ytd.window_last_date == window[-1]

    # Relative to the anchor, not the window's last day.
    earlier = resolve_period(window, anchor="2026-05-14", period="qtd")
    assert earlier.start_date == "2026-04-01" and earlier.days[-1] == "2026-05-14"


def test_custom_periods_and_refusals(stored) -> None:
    window = _window(stored[0])
    first, last = window[0], window[-1]

    custom = resolve_period(window, anchor=last, start_date="2025-03-03", end_date="2025-03-31")
    assert custom.kind == "custom"
    assert custom.days == [d for d in window if "2025-03-03" <= d <= "2025-03-31"]
    to_cutoff = resolve_period(window, anchor=last, period="custom", start_date="2026-11-20")
    assert to_cutoff.end_date == last and to_cutoff.days[-1] == last
    whole = resolve_period(window, anchor=last, start_date=first, end_date=last)
    assert whole.days == window

    with pytest.raises(AttributionPeriodError) as outside:
        resolve_period(window, anchor=last, start_date="2023-01-02", end_date="2025-06-30")
    assert first in str(outside.value) and last in str(outside.value)
    with pytest.raises(AttributionPeriodError) as after:
        resolve_period(window, anchor=last, start_date="2026-11-02", end_date="2026-12-31")
    assert first in str(after.value) and last in str(after.value)
    with pytest.raises(AttributionPeriodError, match="after end_date"):
        resolve_period(window, anchor=last, start_date="2026-03-02", end_date="2026-02-02")
    with pytest.raises(AttributionPeriodError, match="not both"):
        resolve_period(window, anchor=last, period="ytd", start_date="2026-03-02")
    with pytest.raises(AttributionPeriodError, match="needs start_date"):
        resolve_period(window, anchor=last, period="custom")
    with pytest.raises(AttributionPeriodError, match="no trading days"):
        resolve_period(window, anchor=last, start_date="2026-11-21", end_date="2026-11-22")
    with pytest.raises(AttributionPeriodError, match="unknown period"):
        resolve_period(window, anchor=last, period="weekly")


def test_snapshot_schedule_holds_each_snapshot_until_the_next() -> None:
    book = Portfolio(as_of="2026-01-05", cash=1.0)
    snaps = [
        DatedSnapshot("a", "2026-01-05", book),
        DatedSnapshot("b", "2026-01-08", book, current=True),
    ]
    days = ["2026-01-01", "2026-01-02", "2026-01-05", "2026-01-06", "2026-01-08", "2026-01-09"]
    # Days before the earliest snapshot use its weights.
    assert snapshot_schedule(days, snaps) == [0, 0, 0, 0, 1, 1]
    assert snapshot_schedule(days, snaps[1:]) == [0] * 6


def test_carino_linking_is_exact_where_plain_summing_is_not() -> None:
    rng = np.random.default_rng(7)
    daily = rng.normal(0.001, 0.02, size=(60, 4))  # four buckets a day
    total_daily = daily.sum(axis=1)
    compounded, scale = carino_scales(total_daily)
    assert compounded == pytest.approx(np.prod(1 + total_daily) - 1, abs=1e-14)
    assert abs((scale @ daily).sum() - compounded) <= 1e-14
    assert abs(daily.sum() - compounded) > 1e-4  # the compounding gap
    assert carino_scales(np.zeros(3)) == (0.0, pytest.approx(np.ones(3)))


# --------------------------------------------------------------------------
# Attribution on fixture prices

ONE_BOOK = [("AAPL", 20, 200.0), ("JPM", 15, 200.0), ("XOM", -10, 110.0),
            ("SPY", 5, 500.0), ("ACMEX", 50, 40.0), ("NEWIPO", 30, 30.0)]


@pytest.mark.parametrize("kind", ["mtd", "qtd", "ytd", "custom"])
def test_one_snapshot_book_reconciles_to_its_compounded_return(stored, kind) -> None:
    model, _, _, raw = stored
    window = _window(model)
    book = _book(BOOK_DATE, ONE_BOOK, cash=5000.0)
    period = (
        resolve_period(window, anchor=BOOK_DATE, start_date="2025-02-03", end_date="2025-09-30")
        if kind == "custom"
        else resolve_period(window, anchor=BOOK_DATE, period=kind)
    )
    r = _attribute(stored, [DatedSnapshot("current", BOOK_DATE, book, current=True)], period)

    # Factor + specific + residual = the book's compounded realized return,
    # computed independently from the raw returns at today's weights.
    w = _weights(book)
    realized = _compounded(raw, period.days, [w] * len(period.days))
    assert abs(r.book.realized - realized) <= EXACT
    assert abs(r.book.factor_total + r.book.specific + r.book.residual - realized) <= EXACT
    _reconciles(r.book)
    assert r.label == ATTRIBUTION_LABEL
    assert r.period.trading_days == len(period.days) == len(r.daily)
    # Today's weights over the period: every day before today used them.
    before_today = sum(1 for d in period.days if d < BOOK_DATE)
    assert r.days_using_later_snapshot == before_today > 0
    [snap] = r.snapshots
    assert snap.days == len(period.days) and snap.days_before_as_of == before_today

    # Each day: the identity is exact, and factor contribution = exposure x factor return.
    exposures = {f.factor_code: f.exposure for f in r.book.factors}
    full = model_book(book, model, universe=stored[1], load_returns=stored[2])
    X = sum(m.weight * m.exposures for m in full.modeled)
    for day in r.daily:
        b = day.book
        assert b.explained == b.factor_total + b.specific
        assert b.residual == pytest.approx(b.realized - b.explained, abs=1e-16)
        assert b.realized == pytest.approx(
            float(raw.loc[day.date].reindex(list(w)).fillna(0.0) @ np.array(list(w.values()))),
            abs=1e-15,
        )
        f = model.factor_returns.loc[day.date]
        for j, code in enumerate(full.factor_codes):
            expected = X[j] * f[code] if np.isfinite(f[code]) else 0.0
            assert b.factors[code] == pytest.approx(expected, abs=1e-16)
            assert exposures[code] == pytest.approx(X[j], abs=1e-12)
        assert day.snapshot_id == "current"

    # The residual is the unmodeled holding's return (NEWIPO's short history).
    assert [u.symbol for u in r.unmodeled] == ["NEWIPO"]
    for day in r.daily:
        newipo = raw.loc[day.date, "NEWIPO"]
        expected = w["NEWIPO"] * (newipo if np.isfinite(newipo) else 0.0)
        assert day.book.residual == pytest.approx(expected, abs=1e-12)


def test_two_snapshot_book_holds_each_snapshots_weights(stored) -> None:
    model, _, _, raw = stored
    window = _window(model)
    older = _book("2026-06-30", [("MSFT", 10, 400.0), ("XOM", 20, 100.0)], cash=1000.0)
    current = _book(BOOK_DATE, ONE_BOOK[:3], cash=2000.0)
    snaps = [
        DatedSnapshot("ps_june", "2026-06-30", older),
        DatedSnapshot("current", BOOK_DATE, current, current=True),
    ]
    period = resolve_period(window, anchor=BOOK_DATE, period="ytd")
    r = _attribute(stored, snaps, period)

    before = [d for d in period.days if d < "2026-06-30"]
    june = [d for d in period.days if "2026-06-30" <= d < BOOK_DATE]
    assert r.days_using_later_snapshot == len(before) > 0
    by_id = {s.snapshot_id: s for s in r.snapshots}
    assert by_id["ps_june"].days == len(before) + len(june)
    assert by_id["ps_june"].first_day == period.days[0]
    assert by_id["ps_june"].last_day == june[-1]
    assert by_id["ps_june"].days_before_as_of == len(before)
    assert by_id["current"].days == 1 and by_id["current"].first_day == BOOK_DATE
    assert by_id["current"].current and not by_id["ps_june"].current
    assert [d.snapshot_id for d in r.daily] == ["ps_june"] * (len(before) + len(june)) + [
        "current"
    ]
    assert any(f"{len(before)} of {len(period.days)}" in d for d in r.disclosures)
    assert any(d.startswith(HELD_WEIGHTS_DISCLOSURE) for d in r.disclosures)

    weights = [_weights(older)] * (len(before) + len(june)) + [_weights(current)]
    realized = _compounded(raw, period.days, weights)
    assert abs(r.book.realized - realized) <= EXACT
    assert abs(r.book.factor_total + r.book.specific + r.book.residual - realized) <= EXACT
    _reconciles(r.book)
    # Every holding of both snapshots is modeled: nothing is left unexplained.
    assert r.unmodeled == [] and r.coverage == pytest.approx(1.0)
    assert max(abs(d.book.residual) for d in r.daily) <= 1e-15
    # The period exposure is the day-weighted mean of each snapshot's.
    def exposure(p):
        mb = model_book(p, model, universe=stored[1], load_returns=stored[2])
        return sum(m.weight * m.exposures for m in mb.modeled), mb.factor_codes

    x_june, codes = exposure(older)
    x_now, _ = exposure(current)
    n_june = len(before) + len(june)
    expected = (n_june * x_june + x_now) / len(period.days)
    got = {f.factor_code: f.exposure for f in r.book.factors}
    for j, code in enumerate(codes):
        assert got[code] == pytest.approx(expected[j], abs=1e-12)


def test_benchmark_and_active_legs_reconcile(stored) -> None:
    model, universe, _, raw = stored
    window = _window(model)
    book = _book(BOOK_DATE, ONE_BOOK, cash=5000.0)
    period = resolve_period(window, anchor=BOOK_DATE, period="qtd")
    r = _attribute(stored, [DatedSnapshot("current", BOOK_DATE, book, current=True)], period)

    bench = benchmark("us-large-cap-proxy-50", universe)
    bench_realized = _compounded(raw, period.days, [bench.weights] * len(period.days))
    assert abs(r.benchmark_attribution.realized - bench_realized) <= EXACT
    _reconciles(r.benchmark_attribution)
    assert r.benchmark.id == "us-large-cap-proxy-50" and r.benchmark_coverage == pytest.approx(1.0)
    assert r.benchmark_unmodeled == []
    assert US_LARGE_CAP_PROXY_DISCLOSURE in r.disclosures

    a, b, m = r.active, r.book, r.benchmark_attribution
    buckets = sum(f.contribution for f in a.factors) + a.specific + a.residual
    assert abs(buckets - (b.realized - m.realized)) <= EXACT
    assert a.realized == b.realized - m.realized
    assert a.specific == b.specific - m.specific and a.residual == b.residual - m.residual
    for fa, fb, fm in zip(a.factors, b.factors, m.factors, strict=True):
        assert fa.factor_code == fb.factor_code == fm.factor_code
        assert fa.contribution == fb.contribution - fm.contribution
        assert fa.exposure == pytest.approx(fb.exposure - fm.exposure, abs=1e-15)
    for day in r.daily:
        assert day.active.realized == pytest.approx(
            day.book.realized - day.benchmark.realized, abs=1e-16
        )
        assert day.active.residual == pytest.approx(
            day.active.realized - day.active.explained, abs=1e-15
        )


def test_attribution_refuses_an_unknown_benchmark(stored) -> None:
    window = _window(stored[0])
    book = _book(BOOK_DATE, ONE_BOOK[:2])
    with pytest.raises(UnknownBenchmarkError):
        _attribute(
            stored,
            [DatedSnapshot("current", BOOK_DATE, book, current=True)],
            resolve_period(window, anchor=BOOK_DATE),
            benchmark_id="SPY",
        )


# --------------------------------------------------------------------------
# The route


@pytest.fixture
def estimate_calls(monkeypatch) -> list[str]:
    calls: list[str] = []
    real = risk_models.estimate_risk_model

    def counting(history, *, as_of):
        calls.append(as_of)
        return real(history, as_of=as_of)

    monkeypatch.setattr(risk_models, "estimate_risk_model", counting)
    return calls


@pytest.fixture
def api(tmp_path: Path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tradingagents.api.app import create_app

    url = f"sqlite:///{tmp_path / 'attribution_api.db'}"
    client = TestClient(create_app(database_url=url))
    factory = SessionFactory(create_engine_from_url(url))
    yield client
    factory.engine.dispose()


HEADERS = {"X-Workspace-Id": "ws_attribution_api"}
ROUTE = "/v1/portfolios/current/factor-attribution"


def _save(client, as_of, positions, cash, *, current=False):
    body = {"portfolio": {"as_of": as_of, "cash": cash, "positions": positions}}
    if current:
        body.update(activate=True, snapshot_id="current")
    resp = client.post("/v1/portfolios", headers=HEADERS, json=body)
    assert resp.status_code == 201, resp.text


CURRENT = [
    {"symbol": "AAPL", "quantity": 20, "current_price": 200},
    {"symbol": "JPM", "quantity": 15, "current_price": 200},
    {"symbol": "SPY", "quantity": 5, "current_price": 500, "asset_type": "etf"},
    {"symbol": "NEWIPO", "quantity": 30, "current_price": 30},
]


def test_factor_attribution_route_on_fixture_prices(api, estimate_calls) -> None:
    client = api
    assert client.get(ROUTE, headers=HEADERS).status_code == 404
    unknown = client.get(ROUTE, headers=HEADERS, params={"benchmark_id": "SPY"})
    assert unknown.status_code == 422 and "us-large-cap-proxy-50" in unknown.json()["detail"]
    assert estimate_calls == []

    _save(client, "2026-06-30", [{"symbol": "MSFT", "quantity": 10, "current_price": 400}], 1000)
    _save(client, BOOK_DATE, CURRENT, 5000, current=True)
    risk = client.get("/v1/portfolios/current/factor-risk", headers=HEADERS).json()

    results = {}
    for name, params in {
        "mtd": {},
        "qtd": {"period": "qtd"},
        "ytd": {"period": "ytd", "benchmark_id": "us-large-cap-proxy-50"},
        "custom": {"start_date": "2025-03-03", "end_date": "2026-08-31", "price_source": "fixture"},
    }.items():
        resp = client.get(ROUTE, headers=HEADERS, params=params)
        assert resp.status_code == 200, (name, resp.text)
        r = resp.json()
        results[name] = r
        assert r["period"]["kind"] == name
        assert r["label"] == "Realized attribution: what explained past returns, not predicted risk"
        assert r["model_version"] == risk["model_version"]
        assert r["price_source"] == "fixture" and r["illustrative"] is True
        assert r["units"] == "return" and r["linking"] == "carino"
        for leg in ("book", "benchmark_attribution", "active"):
            t = r[leg]
            total = sum(f["contribution"] for f in t["factors"]) + t["specific"] + t["residual"]
            assert abs(total - t["realized"]) <= EXACT, (name, leg)
            assert t["explained"] == pytest.approx(t["factor_total"] + t["specific"], abs=1e-15)
            assert {"factor_id", "factor_code", "factor_name", "exposure", "contribution"} <= set(
                t["factors"][0]
            )
        assert abs(
            r["active"]["realized"]
            - (r["book"]["realized"] - r["benchmark_attribution"]["realized"])
        ) <= EXACT
        assert len(r["daily"]) == r["period"]["trading_days"]
        assert {"date", "snapshot_id", "book", "benchmark", "active"} <= set(r["daily"][0])
        assert FIXED_EXPOSURES_ATTRIBUTION_DISCLOSURE in r["disclosures"]
        assert any(d.startswith(HELD_WEIGHTS_DISCLOSURE) for d in r["disclosures"])
        assert [u["symbol"] for u in r["unmodeled"]] == ["NEWIPO"] or name == "custom"
        assert 0 < r["coverage"] <= 1
        json.dumps(r)
    # One version for the book's date, shared with factor-risk.
    assert estimate_calls == [BOOK_DATE]

    mtd, ytd, custom = results["mtd"], results["ytd"], results["custom"]
    assert mtd["period"]["start_date"] == "2026-11-01"
    assert mtd["period"]["anchor_date"] == BOOK_DATE == mtd["period"]["last_day"]
    assert ytd["period"]["start_date"] == "2026-01-01"
    # Two snapshots: June's weights until the current book's date.
    assert [s["snapshot_id"] for s in ytd["snapshots"]][-1] == "current"
    june = ytd["snapshots"][0]
    assert june["as_of"] == "2026-06-30" and june["days_before_as_of"] > 0
    assert ytd["days_using_later_snapshot"] == june["days_before_as_of"]
    # A custom period ending before the current book only uses June's weights.
    assert [s["as_of"] for s in custom["snapshots"]] == ["2026-06-30"]
    assert custom["unmodeled"] == [] and custom["period"]["last_day"] == "2026-08-31"

    outside = client.get(
        ROUTE, headers=HEADERS, params={"start_date": "2020-01-02", "end_date": "2025-06-30"}
    )
    assert outside.status_code == 422
    first, last = ytd["period"]["window_first_date"], ytd["period"]["window_last_date"]
    assert first in outside.json()["detail"] and last in outside.json()["detail"]
    both = client.get(ROUTE, headers=HEADERS, params={"period": "mtd", "start_date": "2026-11-02"})
    assert both.status_code == 422
    assert client.get(ROUTE, headers=HEADERS, params={"start_date": "11/02/2026"}).status_code == 422
    assert client.get(ROUTE, headers=HEADERS, params={"period": "weekly"}).status_code == 422
    assert client.get(ROUTE, headers=HEADERS, params={"benchmark_id": "SPY"}).status_code == 422
    assert estimate_calls == [BOOK_DATE]
