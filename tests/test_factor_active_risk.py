"""Benchmark, active risk and GET /v1/portfolios/current/active-risk (Batch 3,
§15) on fixture prices.

No test touches the network: prices come from fixtures
(ALPHADESK_FACTOR_PRICE_SOURCE=fixture) and the live downloader is patched to
fail loudly.
"""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

import numpy as np
import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices, risk_model as risk_models
from tradingagents.factor_intelligence.active_risk import (
    ACTIVE_WEIGHT_EPSILON,
    BENCHMARKS,
    DEFAULT_BENCHMARK_ID,
    TOP_CONTRIBUTORS,
    TRACKING_ERROR_DISCLOSURE,
    US_LARGE_CAP_PROXY_DISCLOSURE,
    US_LARGE_CAP_PROXY_ID,
    US_LARGE_CAP_PROXY_LABEL,
    UnknownBenchmarkError,
    active_risk,
    benchmark,
    portfolio_active_risk,
)
from tradingagents.factor_intelligence.factor_returns import fixture_universe_exposures
from tradingagents.factor_intelligence.fixtures import fixture_snapshot
from tradingagents.factor_intelligence.portfolio_risk import (
    EXPOSURES_FROM_FUNDAMENTALS,
    EXPOSURES_FROM_MODEL,
    EXPOSURES_FROM_RETURNS,
    market_portfolio_exposures,
    model_book,
    portfolio_factor_risk,
    residuals_against_factor_returns,
)
from tradingagents.factor_intelligence.service import FactorIntelligenceService
from tradingagents.factor_intelligence.universe import ESTIMATION_UNIVERSE
from tradingagents.persistence.session import SessionFactory, create_engine_from_url
from tradingagents.portfolio.schemas import Portfolio, Position

pytestmark = pytest.mark.server

BOOK_DATE = "2026-11-27"  # a Friday
TOL = 1e-6

# The factor-risk API test book: a universe long and short, an ETF, a
# synthetic outsider, a 40-day listing, and a cash sweep row.
BOOK_CSV = """Symbol,Qty,Avg Cost,Last Price,Market Value
AAPL,20,150.00,200.00,"$4,000.00"
JPM,15,180.00,200.00,"$3,000.00"
XOM,-10,100.00,110.00,"-$1,100.00"
SPY,5,450.00,500.00,"$2,500.00"
ACMEX,50,35.00,40.00,"$2,000.00"
NEWIPO,30,25.00,30.00,$900.00
SPAXX,,,,"$5,000.00"
"""

# Holdings outside the universe the seeded books draw from: an ETF, a gold
# ETF, a synthetic name, a classified fixture name and a too-short listing.
OUTSIDERS = {"SPY": "etf", "GLD": "etf", "ACMEX": "stock", "NEWIPO": "stock"}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


@pytest.fixture(scope="module")
def stored(tmp_path_factory):
    """The fixture risk version for BOOK_DATE, and a returns loader that loads
    every candidate holding's fixture returns once."""
    mp = pytest.MonkeyPatch()
    mp.setenv(prices.PRICE_SOURCE_ENV, "fixture")
    path = tmp_path_factory.mktemp("active") / "stored.db"
    factory = SessionFactory(create_engine_from_url(f"sqlite:///{path}"))
    factory.create_all()
    with factory.session_scope() as session:
        svc = FactorIntelligenceService(session, workspace_id="ws")
        version = svc.ensure_risk_model(BOOK_DATE)
        model = svc.load_risk_model(version.id or "")
    factory.engine.dispose()
    mp.undo()

    everything = prices.load_holding_returns(
        [*ESTIMATION_UNIVERSE, *OUTSIDERS],
        dates=[str(d) for d in model.factor_returns.index],
        price_source="fixture",
        as_of=BOOK_DATE,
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

    universe = fixture_universe_exposures(as_of=BOOK_DATE)
    return model, universe, load_returns


def _book(positions: list[tuple[str, float, float]], cash: float = 0.0) -> Portfolio:
    return Portfolio(
        as_of=BOOK_DATE,
        cash=cash,
        positions=[
            Position(
                symbol=s, quantity=q, current_price=p, asset_type=OUTSIDERS.get(s, "stock")
            )
            for s, q, p in positions
        ],
    )


# --------------------------------------------------------------------------
# The benchmark


def test_benchmark_is_the_universe_cap_weighted_by_its_stored_market_caps() -> None:
    universe = fixture_universe_exposures(as_of=BOOK_DATE)
    bench = benchmark(US_LARGE_CAP_PROXY_ID, universe)
    assert bench.id == "us-large-cap-proxy-50"
    assert bench.label == "US large-cap proxy (50 stocks)"
    assert "weights from stored market caps, not live index weights; not SPY" in bench.disclosure
    assert "proxy" in bench.disclosure and "estimation universe" in bench.disclosure
    assert list(bench.weights) == list(ESTIMATION_UNIVERSE)
    assert len(bench.weights) == 50
    assert sum(bench.weights.values()) == pytest.approx(1.0, abs=1e-12)
    assert all(w > 0 for w in bench.weights.values())

    caps = {s: fixture_snapshot(s, as_of=BOOK_DATE).market_cap for s in ESTIMATION_UNIVERSE}
    total = sum(caps.values())
    for symbol, w in bench.weights.items():
        assert w == pytest.approx(caps[symbol] / total, rel=1e-12)
        assert bench.market_caps[symbol] == caps[symbol]

    # The same cap weights the returns-based exposures' market move uses.
    codes = list(universe.factor_codes)
    x = universe.frame().loc[list(bench.weights)].to_numpy()
    assert np.allclose(
        np.array(list(bench.weights.values())) @ x,
        market_portfolio_exposures(universe, codes),
        atol=1e-15,
    )


def test_one_fixed_benchmark_and_unknown_ids_are_refused() -> None:
    assert list(BENCHMARKS) == [US_LARGE_CAP_PROXY_ID] == [DEFAULT_BENCHMARK_ID]
    universe = fixture_universe_exposures(as_of=BOOK_DATE)
    for bad in ("SPY", "sp500", "", "US-LARGE-CAP-PROXY-50"):
        with pytest.raises(UnknownBenchmarkError, match="unknown benchmark_id"):
            benchmark(bad, universe)
    out = benchmark(US_LARGE_CAP_PROXY_ID, universe).out()
    assert "SPY" not in {w.symbol for w in out.weights}
    assert out.constituent_count == 50


# --------------------------------------------------------------------------
# The modeled-book step


def test_model_book_lists_exposures_by_method_and_residuals_of_every_modeled_holding(
    stored,
) -> None:
    model, universe, load_returns = stored
    book = _book(
        [("AAPL", 20, 200.0), ("JPM", 15, 200.0), ("XOM", -10, 110.0), ("SPY", 5, 500.0),
         ("ACMEX", 50, 40.0), ("NEWIPO", 30, 30.0), ("GLD", 3, 100.0)],
        cash=5000.0,
    )
    mb = model_book(book, model, universe=universe, load_returns=load_returns)

    assert mb.symbols == ["AAPL", "ACMEX", "GLD", "JPM", "SPY", "XOM"]
    assert mb.exposures_by_method() == {
        EXPOSURES_FROM_MODEL: ["AAPL", "JPM", "XOM"],
        EXPOSURES_FROM_RETURNS: ["ACMEX", "GLD", "SPY"],
    }
    assert [u.symbol for u in mb.unmodeled] == ["NEWIPO"]
    assert sum(mb.weights.values()) + mb.cash_weight == pytest.approx(1.0)
    assert {r.symbol for r in mb.low_confidence} >= {"ACMEX", "GLD", "SPY"}

    # Residuals: each modeled holding's return less its exposures times the
    # factor returns, on the version's dates.
    assert list(mb.residuals.columns) == mb.symbols
    assert list(mb.residuals.index) == list(model.factor_returns.index)
    frame = mb.returns.reindex(columns=mb.symbols)
    frame.index = model.factor_returns.index
    want = residuals_against_factor_returns(
        frame, mb.exposure_frame(), model.factor_returns.reindex(columns=mb.factor_codes)
    )
    assert np.allclose(mb.residuals.to_numpy(), want.to_numpy(), equal_nan=True)
    assert mb.residuals["AAPL"].notna().sum() > 200

    # The factor-risk report decomposes exactly this modeled book.
    report = portfolio_factor_risk(
        book, model, workspace_id="ws", portfolio_id="current",
        universe=universe, load_returns=load_returns,
    )
    d = mb.decompose()
    assert report.total_volatility == d.total_volatility
    assert [h.symbol for h in report.holding_contributions] == mb.symbols
    assert report.coverage == mb.coverage
    assert report.unmodeled == mb.unmodeled
    assert report.low_confidence == mb.low_confidence
    assert report.disclosures == mb.disclosures


def test_a_classified_outsider_keeps_fundamentals_exposures_in_the_modeled_book(stored) -> None:
    model, universe, load_returns = stored
    # NEWIPO has fixture fundamentals (Technology) but too short a history.
    mb = model_book(
        _book([("NVDA", 1, 100.0), ("NEWIPO", 1, 30.0)]), model,
        universe=universe, load_returns=load_returns,
    )
    assert mb.exposures_by_method() == {EXPOSURES_FROM_MODEL: ["NVDA"]}
    assert mb.unmodeled[0].reason == "fewer than 60 observations"
    assert EXPOSURES_FROM_FUNDAMENTALS not in mb.exposures_by_method()


# --------------------------------------------------------------------------
# Active risk


def _random_book(rng: np.random.Generator, kind: str, bench_weights: dict[str, float]):
    universe = list(ESTIMATION_UNIVERSE)
    outsiders = list(OUTSIDERS)
    if kind == "benchmark":
        # The benchmark itself, at a random NAV.
        nav = float(rng.uniform(1e4, 1e7))
        return _book([(s, w * nav, 1.0) for s, w in bench_weights.items()])
    if kind == "single":
        symbol = str(rng.choice(universe + outsiders[:3]))
        return _book([(symbol, float(rng.uniform(1, 100)), float(rng.uniform(10, 500)))])
    n = int(rng.integers(2, 15))
    names = list(rng.choice(universe, size=n, replace=False))
    if rng.random() < 0.5:
        names += list(rng.choice(outsiders, size=int(rng.integers(1, 4)), replace=False))
    positions = []
    for s in names:
        qty = float(rng.uniform(1, 100))
        if kind == "long_short" and rng.random() < 0.4:
            qty = -qty
        positions.append((str(s), qty, float(rng.uniform(10, 500))))
    gross = sum(abs(q * p) for _, q, p in positions)
    net = sum(q * p for _, q, p in positions)
    cash = 0.0
    if kind == "cash":
        cash = float(rng.uniform(0.05, 1.0)) * gross
    if net + cash <= 0:  # a net-short book needs cash to have a positive NAV
        cash = gross - net
    return _book(positions, cash=cash)


KINDS = ("long_only", "long_short", "benchmark", "single", "cash")


@pytest.mark.parametrize("chunk", range(4))
def test_tracking_error_reconciles_over_200_seeded_books(stored, chunk) -> None:
    """Long-only, long/short, the benchmark itself (tracking error 0), one
    name, and books with cash: 50 seeded books per chunk, 200 in all."""
    model, universe, load_returns = stored
    bench = benchmark(US_LARGE_CAP_PROXY_ID, universe)
    for seed in range(chunk * 50, (chunk + 1) * 50):
        rng = np.random.default_rng(seed)
        kind = KINDS[seed % len(KINDS)]
        portfolio = _random_book(rng, kind, bench.weights)
        mb = model_book(portfolio, model, universe=universe, load_returns=load_returns)
        r = active_risk(mb, bench, workspace_id="ws", portfolio_id="current")
        where = f"seed {seed} ({kind})"

        # Active weights over the union of book and benchmark names.
        rows = {h.symbol: h for h in r.holding_contributions}
        assert set(rows) == set(mb.symbols) | set(bench.weights), where
        for s, h in rows.items():
            assert h.portfolio_weight == pytest.approx(mb.weights.get(s, 0.0), abs=1e-15)
            assert h.benchmark_weight == pytest.approx(bench.weights.get(s, 0.0), abs=1e-15)
            want = h.portfolio_weight - h.benchmark_weight
            if abs(want) < ACTIVE_WEIGHT_EPSILON:
                want = 0.0
            assert h.active_weight == pytest.approx(want, abs=1e-15), where
            assert h.held == (s in mb.weights)
            assert h.in_benchmark == (s in bench.weights)
            if not h.held:
                assert h.active_weight == -bench.weights[s]
            if not h.in_benchmark:
                assert h.active_weight == mb.weights[s]

        # Active factor exposures = book - benchmark, both reported.
        X = np.array([mb.universe.frame().loc[s].reindex(mb.factor_codes).fillna(0).to_numpy()
                      if s not in mb.weights or s in ESTIMATION_UNIVERSE
                      else mb.exposure_frame().loc[s].to_numpy()
                      for s in rows])
        w_book = np.array([rows[s].portfolio_weight for s in rows])
        w_bench = np.array([rows[s].benchmark_weight for s in rows])
        a = np.array([rows[s].active_weight for s in rows])
        book_x = mb.decompose().factor_contributions
        for j, c in enumerate(r.factor_contributions):
            assert c.factor_code == mb.factor_codes[j]
            assert c.book_exposure == pytest.approx(book_x[j].exposure, abs=1e-12), where
            assert c.book_exposure == pytest.approx(float(w_book @ X[:, j]), abs=1e-12)
            assert c.benchmark_exposure == pytest.approx(float(w_bench @ X[:, j]), abs=1e-12)
            assert c.active_exposure == pytest.approx(
                c.book_exposure - c.benchmark_exposure, abs=1e-12
            ), where

        # Tracking error is the active book's modeled volatility ...
        spec = {m.symbol: m.specific_variance for m in mb.modeled}
        for s in bench.weights:
            spec.setdefault(s, float(model.specific_risk.loc[s, "specific_variance"]))
        D = np.diag([spec[s] for s in rows])
        te = math.sqrt(max(float(a @ (X @ mb.covariance @ X.T + D) @ a), 0.0))
        assert r.tracking_error == pytest.approx(te, rel=1e-9, abs=1e-12), where

        # ... and its contributions reconcile to it.
        components = sum(c.component_risk for c in r.factor_contributions)
        assert abs(components + r.specific_contribution.component_risk - r.tracking_error) <= TOL
        assert abs(sum(h.component_risk for h in rows.values()) - r.tracking_error) <= TOL
        assert r.factor_variance + r.specific_variance == pytest.approx(
            r.tracking_variance, abs=1e-12
        )
        assert r.reconciled and r.reconciliation_residual <= TOL, where
        if r.tracking_error > 0:
            pct = sum(c.percentage_of_tracking_error for c in r.factor_contributions)
            assert abs(pct + r.specific_contribution.percentage_of_tracking_error - 1) <= TOL
            assert abs(sum(h.percentage_of_tracking_error for h in rows.values()) - 1) <= TOL

        # The book equal to the benchmark has no active risk.
        if kind == "benchmark":
            assert r.tracking_error == 0.0, where
            assert all(h.active_weight == 0.0 for h in rows.values())
            assert r.top_contributors == []
        else:
            assert r.tracking_error > 0, where

        # The top contributors are the largest |component| holdings.
        top = r.top_contributors
        assert len(top) <= TOP_CONTRIBUTORS
        sizes = sorted((abs(h.component_risk) for h in rows.values()), reverse=True)
        assert [abs(h.component_risk) for h in top] == sizes[: len(top)]

        # Coverage and the lists come from the modeled book.
        assert r.coverage == mb.coverage
        assert r.benchmark_coverage == pytest.approx(1.0)
        assert r.unmodeled == mb.unmodeled
        assert r.benchmark_unmodeled == []
        assert r.low_confidence == mb.low_confidence
        assert r.disclosures[: len(mb.disclosures)] == mb.disclosures
        assert US_LARGE_CAP_PROXY_DISCLOSURE in r.disclosures
        assert TRACKING_ERROR_DISCLOSURE in r.disclosures


def test_portfolio_active_risk_refuses_an_unknown_benchmark(stored) -> None:
    model, universe, load_returns = stored
    with pytest.raises(UnknownBenchmarkError):
        portfolio_active_risk(
            _book([("AAPL", 1, 100.0)]), model, workspace_id="ws", portfolio_id="current",
            benchmark_id="SPY", universe=universe, load_returns=load_returns,
        )


def test_a_benchmark_name_the_version_has_no_estimate_for_is_listed_not_hidden(stored) -> None:
    model, universe, load_returns = stored
    specific = model.specific_risk.copy()
    specific.loc["NVDA", "status"] = "insufficient_history"
    specific.loc["NVDA", "observation_count"] = 12
    thin = dataclasses.replace(model, specific_risk=specific)
    r = portfolio_active_risk(
        _book([("AAPL", 10, 100.0)]), thin, workspace_id="ws", portfolio_id="current",
        universe=universe, load_returns=load_returns,
    )
    (left,) = r.benchmark_unmodeled
    bench = benchmark(US_LARGE_CAP_PROXY_ID, universe)
    assert left.symbol == "NVDA" and left.weight == bench.weights["NVDA"]
    assert left.reason == "fewer than 60 observations"
    assert "NVDA" not in {h.symbol for h in r.holding_contributions}
    assert r.benchmark_coverage == pytest.approx(1 - bench.weights["NVDA"])
    assert r.active_coverage < 1.0
    assert r.reconciled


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

    url = f"sqlite:///{tmp_path / 'active_api.db'}"
    client = TestClient(create_app(database_url=url))
    factory = SessionFactory(create_engine_from_url(url))
    yield client
    factory.engine.dispose()


HEADERS = {"X-Workspace-Id": "ws_active_api"}
ROUTE = "/v1/portfolios/current/active-risk"


def _import_book(client) -> None:
    preview = client.post(
        "/v1/portfolios/import/preview",
        headers=HEADERS,
        json={"content": BOOK_CSV, "as_of": BOOK_DATE},
    )
    assert preview.status_code == 200, preview.text
    confirm = client.post(
        "/v1/portfolios/import/confirm",
        headers=HEADERS,
        json={"portfolio": preview.json()["portfolio"], "snapshot_id": "current"},
    )
    assert confirm.status_code == 201, confirm.text


def _strings(value, path=""):
    """Every (path, string) in a JSON value, keys included."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield f"{path}.{k}#key", k
            yield from _strings(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{path}[{i}]")
    elif isinstance(value, str):
        yield path, value


def test_active_risk_route_on_fixture_prices(api, estimate_calls) -> None:
    client = api

    assert client.get(ROUTE, headers=HEADERS).status_code == 404
    assert client.get(ROUTE, headers=HEADERS, params={"benchmark_id": "SPY"}).status_code == 422
    assert estimate_calls == []

    _import_book(client)
    risk = client.get("/v1/portfolios/current/factor-risk", headers=HEADERS).json()
    resp = client.get(ROUTE, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    r = resp.json()
    # One version for the book's date, shared with factor-risk.
    assert estimate_calls == [BOOK_DATE]
    assert r["model_version"] == risk["model_version"]
    assert r["model_version"]["effective_date"] == BOOK_DATE
    assert r["price_source"] == "fixture" and r["illustrative"] is True
    assert r["effective_date"] == BOOK_DATE
    assert r["units"] == "annualized"

    # The benchmark: the labeled proxy, never SPY.
    b = r["benchmark"]
    assert b["id"] == "us-large-cap-proxy-50"
    assert b["label"] == "US large-cap proxy (50 stocks)" == US_LARGE_CAP_PROXY_LABEL
    assert b["constituent_count"] == 50 == len(b["weights"])
    assert sum(w["weight"] for w in b["weights"]) == pytest.approx(1.0, abs=1e-12)
    assert "not live index weights; not SPY" in b["disclosure"]
    assert b["disclosure"] in r["disclosures"]
    for path, text in _strings(b):
        if path == ".disclosure":
            assert text.count("SPY") == 1 and text.rstrip(".").endswith("not SPY")
        else:
            assert "SPY" not in text, path
    for path, text in _strings(r):
        if "benchmark" in path.lower() and "SPY" in text:
            assert path == ".benchmark.disclosure", path
    held_spy = next(h for h in r["holding_contributions"] if h["symbol"] == "SPY")
    assert held_spy["held"] is True and held_spy["in_benchmark"] is False
    assert held_spy["benchmark_weight"] == 0.0

    # Reconciliation, same rule as total risk.
    te = r["tracking_error"]
    assert te > 0
    assert r["tracking_variance"] == pytest.approx(te**2, abs=1e-12)
    factors = sum(c["component_risk"] for c in r["factor_contributions"])
    specific = r["specific_contribution"]
    assert abs(factors + specific["component_risk"] - te) <= TOL
    assert abs(sum(h["component_risk"] for h in r["holding_contributions"]) - te) <= TOL
    pct = sum(c["percentage_of_tracking_error"] for c in r["factor_contributions"])
    assert abs(pct + specific["percentage_of_tracking_error"] - 1) <= TOL
    assert abs(sum(h["percentage_of_tracking_error"] for h in r["holding_contributions"]) - 1) <= TOL
    assert r["reconciled"] is True and r["reconciliation_tolerance"] == TOL
    for c in r["factor_contributions"]:
        assert c["active_exposure"] == pytest.approx(
            c["book_exposure"] - c["benchmark_exposure"], abs=1e-12
        )
    book_x = {c["factor_code"]: c["exposure"] for c in risk["factor_contributions"]}
    assert {c["factor_code"]: c["book_exposure"] for c in r["factor_contributions"]} == (
        pytest.approx(book_x, abs=1e-12)
    )

    # Non-universe holdings: active weight is the book weight.
    rows = {h["symbol"]: h for h in r["holding_contributions"]}
    risk_weights = {h["symbol"]: h["portfolio_weight"] for h in risk["holding_contributions"]}
    for symbol in ("SPY", "ACMEX"):
        assert rows[symbol]["in_estimation_universe"] is False
        assert rows[symbol]["active_weight"] == rows[symbol]["portfolio_weight"]
        assert rows[symbol]["active_weight"] == pytest.approx(risk_weights[symbol])
    # A universe name held: book minus benchmark; one not held: minus benchmark.
    bench = {w["symbol"]: w["weight"] for w in b["weights"]}
    assert rows["AAPL"]["active_weight"] == pytest.approx(risk_weights["AAPL"] - bench["AAPL"])
    assert rows["XOM"]["active_weight"] == pytest.approx(risk_weights["XOM"] - bench["XOM"])
    assert rows["MSFT"]["active_weight"] == -bench["MSFT"]
    assert rows["MSFT"]["held"] is False
    assert set(rows) == set(bench) | set(risk_weights)
    assert 0 < len(r["top_contributors"]) <= TOP_CONTRIBUTORS

    # Coverage, unmodeled and low-confidence lists match factor-risk's.
    assert r["coverage"] == risk["coverage"]
    assert r["unmodeled"] == risk["unmodeled"]
    assert [u["symbol"] for u in r["unmodeled"]] == ["NEWIPO"]
    assert r["low_confidence"] == risk["low_confidence"]
    assert r["disclosures"][: len(risk["disclosures"])] == risk["disclosures"]
    assert r["benchmark_unmodeled"] == []
    assert r["benchmark_coverage"] == pytest.approx(1.0)
    json.dumps(r)  # plain JSON

    # Explicit parameters, and refusals.
    again = client.get(
        ROUTE, headers=HEADERS,
        params={"benchmark_id": "us-large-cap-proxy-50", "price_source": "fixture"},
    )
    assert again.status_code == 200
    assert again.json()["tracking_error"] == te
    unknown = client.get(ROUTE, headers=HEADERS, params={"benchmark_id": "SPY"})
    assert unknown.status_code == 422
    assert "us-large-cap-proxy-50" in unknown.json()["detail"]
    bad_source = client.get(ROUTE, headers=HEADERS, params={"price_source": "yahoo"})
    assert bad_source.status_code == 422
    assert estimate_calls == [BOOK_DATE]


def test_active_risk_with_no_positive_nav_is_422(api) -> None:
    client = api
    saved = client.post(
        "/v1/portfolios",
        headers=HEADERS,
        json={
            "activate": True,
            "portfolio": {
                "as_of": BOOK_DATE,
                "cash": 100,
                "positions": [{"symbol": "AAPL", "quantity": -10, "current_price": 200}],
            },
        },
    )
    assert saved.status_code in {200, 201}, saved.text
    resp = client.get(ROUTE, headers=HEADERS)
    assert resp.status_code == 422
    assert "NAV" in resp.json()["detail"]
