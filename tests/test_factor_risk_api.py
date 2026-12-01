"""GET /v1/portfolios/current/factor-risk (Batch 2, §14) on fixture prices.

No test touches the network: prices come from fixtures
(ALPHADESK_FACTOR_PRICE_SOURCE=fixture) and the live downloader is patched to
fail loudly, or to serve canned closes where a live path is under test.
"""

from __future__ import annotations

import dataclasses
import functools
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices, risk_model as risk_models
from tradingagents.factor_intelligence.catalog import MODEL_NAME
from tradingagents.factor_intelligence.covariance import (
    SHRINKAGE_TARGET,
    covariance_parameters,
    estimate_factor_covariance,
    ewma_weights,
)
from tradingagents.factor_intelligence.factor_returns import (
    FIXED_EXPOSURES_DISCLOSURE,
    fixture_universe_exposures,
    holding_exposures,
)
from tradingagents.factor_intelligence.portfolio_risk import (
    EXPOSURES_FROM_FUNDAMENTALS,
    EXPOSURES_FROM_MODEL,
    EXPOSURES_FROM_RETURNS,
    ILLUSTRATIVE_DISCLOSURE,
    LIMITATIONS_DISCLOSURES,
    NO_PRICES,
    REALIZED_VOLATILITY_DISCLOSURE,
    RETURNS_BASED_EXPOSURES_DISCLOSURE,
    SECTOR_NOT_ESTIMATED,
    SYNTHETIC_FUNDAMENTALS,
    has_estimated_sector,
    holding_snapshot,
    market_portfolio_exposures,
    portfolio_factor_risk,
    residuals_against_factor_returns,
    time_series_exposures,
)
from tradingagents.factor_intelligence.risk_decomposition import decompose_portfolio_risk
from tradingagents.factor_intelligence.schemas import ModelStatus
from tradingagents.factor_intelligence.service import FactorIntelligenceService
from tradingagents.persistence.models import PortfolioFactorExposureRow
from tradingagents.persistence.repositories.factor_intelligence import (
    FactorIntelligenceRepository,
)
from tradingagents.persistence.session import SessionFactory, create_engine_from_url
from tradingagents.portfolio.schemas import Portfolio, Position

pytestmark = pytest.mark.server

BOOK_DATE = "2026-11-27"  # a Friday
TOL = 1e-6

# A universe long and short, an ETF, a name outside the universe with no
# fixture fundamentals (synthetic), a 40-day listing, and a cash sweep row.
BOOK_CSV = """Symbol,Qty,Avg Cost,Last Price,Market Value
AAPL,20,150.00,200.00,"$4,000.00"
JPM,15,180.00,200.00,"$3,000.00"
XOM,-10,100.00,110.00,"-$1,100.00"
SPY,5,450.00,500.00,"$2,500.00"
ACMEX,50,35.00,40.00,"$2,000.00"
NEWIPO,30,25.00,30.00,$900.00
SPAXX,,,,"$5,000.00"
"""
BOOK_SYMBOLS = {"AAPL", "JPM", "XOM", "SPY", "ACMEX", "NEWIPO"}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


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

    url = f"sqlite:///{tmp_path / 'risk_api.db'}"
    client = TestClient(create_app(database_url=url))
    factory = SessionFactory(create_engine_from_url(url))
    yield client, factory
    factory.engine.dispose()


def _headers(workspace: str = "ws_risk_api") -> dict[str, str]:
    return {"X-Workspace-Id": workspace}


def _import_book(client, headers) -> dict:
    preview = client.post(
        "/v1/portfolios/import/preview",
        headers=headers,
        json={"content": BOOK_CSV, "as_of": BOOK_DATE},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["can_confirm"] is True, body
    confirm = client.post(
        "/v1/portfolios/import/confirm",
        headers=headers,
        json={"portfolio": body["portfolio"], "snapshot_id": "current"},
    )
    assert confirm.status_code == 201, confirm.text
    book = confirm.json()["portfolio"]
    assert book["cash"] == pytest.approx(5000.0)
    assert {p["symbol"] for p in book["positions"]} == BOOK_SYMBOLS
    return book


# --------------------------------------------------------------------------
# The route


def test_factor_risk_on_fixture_prices_reconciles_and_lists_every_holding(
    api, estimate_calls
) -> None:
    client, factory = api
    headers = _headers()

    missing = client.get("/v1/portfolios/current/factor-risk", headers=headers)
    assert missing.status_code == 404
    assert estimate_calls == []

    book = _import_book(client, headers)
    mv = {p["symbol"]: p["quantity"] * p["current_price"] for p in book["positions"]}
    nav = sum(mv.values()) + book["cash"]

    resp = client.get("/v1/portfolios/current/factor-risk", headers=headers)
    assert resp.status_code == 200, resp.text
    r = resp.json()

    # The model version and its source.
    version = r["model_version"]
    assert version["effective_date"] == BOOK_DATE
    assert version["name"] == risk_models.RISK_MODEL_NAME
    assert version["status"] == "active"
    assert version["parameters"]["reconciliation_tolerance"] == TOL
    assert version["parameters"]["price_source"] == "fixture"
    assert r["price_source"] == "fixture"
    assert r["illustrative"] is True
    assert r["effective_date"] == BOOK_DATE
    assert estimate_calls == [BOOK_DATE]

    # Totals reconcile.
    vol = r["total_volatility"]
    assert vol > 0
    assert r["total_variance"] == pytest.approx(vol**2, abs=1e-12)
    assert r["factor_variance"] + r["specific_variance"] == pytest.approx(
        r["total_variance"], abs=1e-12
    )
    assert r["factor_variance_share"] + r["specific_variance_share"] == pytest.approx(1.0, abs=TOL)
    factor_components = sum(c["component_risk"] for c in r["factor_contributions"])
    specific = r["specific_contribution"]
    assert abs(factor_components + specific["component_risk"] - vol) <= TOL
    assert abs(sum(h["component_risk"] for h in r["holding_contributions"]) - vol) <= TOL
    pct = sum(c["percentage_of_total_risk"] for c in r["factor_contributions"])
    assert abs(pct + specific["percentage_of_total_risk"] - 1.0) <= TOL
    assert abs(sum(h["percentage_of_total_risk"] for h in r["holding_contributions"]) - 1) <= TOL
    assert r["reconciliation_tolerance"] == TOL
    assert 0 <= r["reconciliation_residual"] <= TOL
    assert r["reconciled"] is True
    # SECTOR_OTHER has no universe names, so no factor return and no row.
    codes = {c["factor_code"] for c in r["factor_contributions"]}
    assert "MARKET" in codes and "SECTOR_TECHNOLOGY" in codes
    assert "SECTOR_OTHER" not in codes

    # Every holding is listed: modeled or unmodeled, never hidden.
    modeled = {h["symbol"]: h for h in r["holding_contributions"]}
    unmodeled = {u["symbol"]: u for u in r["unmodeled"]}
    assert set(modeled) | set(unmodeled) == BOOK_SYMBOLS
    assert not set(modeled) & set(unmodeled)
    for symbol, h in modeled.items():
        assert h["portfolio_weight"] == pytest.approx(mv[symbol] / nav, abs=1e-12)
    assert modeled["XOM"]["portfolio_weight"] < 0  # a short
    assert modeled["AAPL"]["in_estimation_universe"] is True
    assert modeled["ACMEX"]["in_estimation_universe"] is False
    assert modeled["SPY"]["in_estimation_universe"] is False
    assert modeled["AAPL"]["exposure_method"] == EXPOSURES_FROM_MODEL
    assert modeled["SPY"]["exposure_method"] == EXPOSURES_FROM_RETURNS
    assert modeled["ACMEX"]["exposure_method"] == EXPOSURES_FROM_RETURNS

    # Cash: in NAV, carries no risk.
    assert r["nav"] == pytest.approx(nav)
    assert r["cash_weight"] == pytest.approx(book["cash"] / nav)
    assert "SPAXX" not in modeled and "SPAXX" not in unmodeled

    # The 40-day listing is unmodeled with its weight.
    assert set(unmodeled) == {"NEWIPO"}
    assert unmodeled["NEWIPO"]["reason"] == "fewer than 60 observations"
    assert unmodeled["NEWIPO"]["weight"] == pytest.approx(mv["NEWIPO"] / nav, abs=1e-12)
    gross_modeled = sum(abs(h["portfolio_weight"]) for h in modeled.values())
    gross = gross_modeled + abs(unmodeled["NEWIPO"]["weight"])
    assert r["coverage"] == pytest.approx(gross_modeled / gross, abs=1e-12)
    assert r["coverage"] < 1

    # Low confidence: synthetic fundamentals; no estimated sector for the ETF
    # and the unclassified name.
    low = {(x["symbol"], x["reason"]) for x in r["low_confidence"]}
    assert ("ACMEX", SYNTHETIC_FUNDAMENTALS) in low
    assert ("ACMEX", SECTOR_NOT_ESTIMATED) in low
    assert ("SPY", SECTOR_NOT_ESTIMATED) in low
    assert not {s for s, _ in low} & {"AAPL", "JPM", "XOM"}

    # Disclosures: §30, fixed fundamentals, illustrative.
    disclosures = r["disclosures"]
    for statement in LIMITATIONS_DISCLOSURES:
        assert statement in disclosures
    assert len(LIMITATIONS_DISCLOSURES) == 8
    assert FIXED_EXPOSURES_DISCLOSURE in disclosures
    assert ILLUSTRATIVE_DISCLOSURE in disclosures
    assert RETURNS_BASED_EXPOSURES_DISCLOSURE in disclosures
    assert any(d.startswith("Illustrative: synthetic prices") for d in disclosures)

    # §29: realized volatility of the modeled holdings, at the same weights,
    # on the version's window, and the version's stored backtest.
    realized = r["realized_volatility"]
    assert set(realized["symbols"]) == set(modeled)
    assert realized["half_life_days"] == 90
    assert realized["modeled_volatility"] == pytest.approx(vol, abs=1e-15)
    # ACMEX and SPY have the full window; every modeled holding has a return
    # on each of its 504 days.
    assert realized["days_used"] == 504
    assert realized["first_date"] < realized["last_date"] <= BOOK_DATE
    assert realized["ewma_volatility"] > 0 and realized["full_window_volatility"] > 0
    assert realized["ratio"] == pytest.approx(vol / realized["ewma_volatility"])
    assert realized["full_window_ratio"] == pytest.approx(
        vol / realized["full_window_volatility"]
    )
    assert 0.85 <= realized["ratio"] <= 1.15
    assert realized["disclosure"] == REALIZED_VOLATILITY_DISCLOSURE
    assert "historical" in realized["disclosure"]
    assert "modeled holdings only" in realized["disclosure"]
    assert realized["detail"] is None
    backtest = r["backtest"]
    assert backtest["informational"] is True and backtest["band"] == [0.85, 1.15]
    assert [b["book"] for b in backtest["books"]] == [
        "cap_weighted_universe",
        "equal_weighted_universe",
        "top_10_equal_weighted",
    ]
    with factory.session_scope() as session:
        stored_report = FactorIntelligenceRepository(session).get_validation_report(version["id"])
    assert backtest == stored_report["backtest"]

    # A second request reuses the version: no estimation, same numbers.
    again = client.get("/v1/portfolios/current/factor-risk", headers=headers)
    assert again.status_code == 200, again.text
    assert again.json()["model_version"]["id"] == version["id"]
    assert again.json()["total_volatility"] == pytest.approx(vol, abs=1e-15)
    assert estimate_calls == [BOOK_DATE]

    # Nothing per portfolio is persisted.
    with factory.session_scope() as session:
        assert session.query(PortfolioFactorExposureRow).count() == 0


def test_factor_risk_rejects_an_unknown_price_source(api) -> None:
    client, _ = api
    _import_book(client, _headers())
    bad = client.get(
        "/v1/portfolios/current/factor-risk",
        headers=_headers(),
        params={"price_source": "bogus"},
    )
    assert bad.status_code == 422


def test_factor_risk_with_no_positive_nav_is_422(api) -> None:
    client, _ = api
    saved = client.post(
        "/v1/portfolios",
        headers=_headers(),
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
    resp = client.get("/v1/portfolios/current/factor-risk", headers=_headers())
    assert resp.status_code == 422
    assert "NAV" in resp.json()["detail"]


def test_factor_risk_uses_the_version_for_the_books_date_not_the_latest_active(
    api, estimate_calls
) -> None:
    client, factory = api
    _import_book(client, _headers())
    with factory.session_scope() as session:
        later = FactorIntelligenceService(session, workspace_id="x").ensure_risk_model("2026-11-30")
    resp = client.get("/v1/portfolios/current/factor-risk", headers=_headers())
    assert resp.status_code == 200, resp.text
    version = resp.json()["model_version"]
    assert version["effective_date"] == BOOK_DATE
    assert version["id"] != later.id
    assert estimate_calls == ["2026-11-30", BOOK_DATE]


def test_planted_correlated_size_liquidity_leaves_liquidity_a_small_factor_of_megacap_tech(
    api, monkeypatch
) -> None:
    # Live-sized SIZE/LIQUIDITY returns correlated 0.9 (about 21%/24% a
    # year), planted on raw exposures, for the universe and the holdings alike.
    monkeypatch.setattr(
        prices,
        "synthetic_returns",
        functools.partial(
            prices.synthetic_returns, size_liquidity=prices.CorrelatedSizeLiquidity()
        ),
    )
    client, factory = api
    saved = client.post(
        "/v1/portfolios",
        headers=_headers(),
        json={
            "activate": True,
            "portfolio": {
                "as_of": BOOK_DATE,
                "base_currency": "USD",
                "positions": [
                    {"symbol": "AAPL", "quantity": 50, "current_price": 200},
                    {"symbol": "MSFT", "quantity": 25, "current_price": 400},
                    {"symbol": "NVDA", "quantity": 100, "current_price": 100},
                    {"symbol": "GOOGL", "quantity": 50, "current_price": 200},
                ],
            },
        },
    )
    assert saved.status_code in {200, 201}, saved.text
    resp = client.get("/v1/portfolios/current/factor-risk", headers=_headers())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    weights = {h["symbol"]: h["portfolio_weight"] for h in body["holding_contributions"]}
    assert weights == pytest.approx(dict.fromkeys(("AAPL", "MSFT", "NVDA", "GOOGL"), 0.25))

    share = {c["factor_code"]: c["percentage_of_total_risk"] for c in body["factor_contributions"]}
    top = max(share, key=lambda code: abs(share[code]))
    assert top != "LIQUIDITY", share
    assert abs(share["LIQUIDITY"]) <= 0.10, share
    # The book is large-cap: SIZE carries the size risk, once.
    assert top == "SIZE"
    exposure = {c["factor_code"]: c["exposure"] for c in body["factor_contributions"]}
    assert exposure["SIZE"] < -1.5 and abs(exposure["LIQUIDITY"]) < 1.0

    # The stored version saw the pair through neutralized exposures: not collinear.
    with factory.session_scope() as session:
        stored = FactorIntelligenceService(session, workspace_id="x").load_risk_model(
            body["model_version"]["id"]
        )
    fr = stored.factor_returns
    assert abs(fr["SIZE"].corr(fr["LIQUIDITY"])) < 0.5
    assert body["model_version"]["parameters"]["exposure_neutralize"] == {"LIQUIDITY": "SIZE"}


def _own_diagonal_covariance(frame, **kw):
    """The covariance as built before the target changed: shrunk toward its
    own diagonal."""
    est = estimate_factor_covariance(frame, **kw)
    S, d = est.sample_matrix, 0.1
    return dataclasses.replace(
        est,
        matrix=(1 - d) * S + d * np.diag(np.diag(S)),
        parameters={**est.parameters, "covariance_shrinkage_target": "own diagonal"},
    )


def _use_old_target(patch: pytest.MonkeyPatch) -> None:
    """Build risk versions as before the target changed: covariance shrunk
    toward its own diagonal, recorded on the version (so a new version id)."""
    patch.setattr(
        risk_models,
        "covariance_parameters",
        lambda: {**covariance_parameters(), "covariance_shrinkage_target": "own diagonal"},
    )
    patch.setattr(risk_models, "estimate_factor_covariance", _own_diagonal_covariance)


def test_factor_risk_builds_a_new_version_over_one_stored_under_the_old_target(
    api, estimate_calls
) -> None:
    client, factory = api
    _import_book(client, _headers())

    # A version for the book's date stored under the old own-diagonal target.
    with pytest.MonkeyPatch.context() as old:
        _use_old_target(old)
        with factory.session_scope() as session:
            stale = FactorIntelligenceService(session, workspace_id="x").ensure_risk_model(
                BOOK_DATE
            )
    assert stale.estimation_parameters["covariance_shrinkage_target"] == "own diagonal"
    assert stale.status == ModelStatus.ACTIVE
    current_id = risk_models.risk_model_version_id(BOOK_DATE, "fixture")
    assert stale.id != current_id

    # The next request builds the version under the current parameters and
    # serves it.
    resp = client.get("/v1/portfolios/current/factor-risk", headers=_headers())
    assert resp.status_code == 200, resp.text
    version = resp.json()["model_version"]
    assert version["id"] == current_id
    assert version["effective_date"] == BOOK_DATE
    assert version["parameters"]["covariance_shrinkage_target"] == SHRINKAGE_TARGET
    assert estimate_calls == [BOOK_DATE, BOOK_DATE]

    # The old version stays stored (archived, not deleted), with its numbers.
    with factory.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        kept = repo.get_model(stale.id)
        assert kept is not None and kept.status == ModelStatus.ARCHIVED
        assert repo.get_factor_covariance(stale.id) is not None
        assert repo.get_model(current_id).status == ModelStatus.ACTIVE
        ids = {m.id for m in repo.list_models(risk_models.RISK_MODEL_NAME)}
        assert ids == {stale.id, current_id}

    # And it is reused after that.
    again = client.get("/v1/portfolios/current/factor-risk", headers=_headers())
    assert again.json()["model_version"]["id"] == current_id
    assert estimate_calls == [BOOK_DATE, BOOK_DATE]


def _save_book(client, workspace: str, positions: list[tuple[str, float]]) -> None:
    saved = client.post(
        "/v1/portfolios",
        headers=_headers(workspace),
        json={
            "activate": True,
            "portfolio": {
                "as_of": BOOK_DATE,
                "base_currency": "USD",
                "cash": 10000,
                "positions": [
                    {"symbol": s, "quantity": q, "current_price": 100} for s, q in positions
                ],
            },
        },
    )
    assert saved.status_code in {200, 201}, saved.text


def test_planted_correlated_factors_route_vol_tracks_realized_and_the_old_target_misses(
    api, monkeypatch
) -> None:
    """The brief's check (§29). With live-sized SIZE/LIQUIDITY returns
    correlated 0.9 planted, a long book and a sector long/short book model
    within 15% of their realized EWMA-90 volatility. Under the old
    own-diagonal covariance target the long/short book, hedged across
    correlated sector factors, reads more than 15% high."""
    monkeypatch.setattr(
        prices,
        "synthetic_returns",
        functools.partial(
            prices.synthetic_returns, size_liquidity=prices.CorrelatedSizeLiquidity()
        ),
    )
    client, _ = api
    long_book = [(s, 25) for s in ("AAPL", "MSFT", "NVDA", "GOOGL")]
    # Long Real Estate, short Basic Materials, dollar-neutral.
    long_short = [(s, 10) for s in ("PLD", "AMT", "EQIX", "SPG", "O")] + [
        (s, -10) for s in ("LIN", "SHW", "APD", "FCX", "NEM")
    ]
    _save_book(client, "ws_long", long_book)
    _save_book(client, "ws_long_short", long_short)

    def risk(workspace: str) -> dict:
        resp = client.get("/v1/portfolios/current/factor-risk", headers=_headers(workspace))
        assert resp.status_code == 200, resp.text
        return resp.json()

    current = {ws: risk(ws) for ws in ("ws_long", "ws_long_short")}
    for body in current.values():
        realized = body["realized_volatility"]
        assert realized["half_life_days"] == 90 and realized["days_used"] == 504
        assert realized["modeled_volatility"] == body["total_volatility"]
        assert body["total_volatility"] == pytest.approx(
            realized["ewma_volatility"], rel=0.15
        ), body["model_version"]["id"]
        assert 0.85 <= realized["ratio"] <= 1.15
        assert body["backtest"]["pass"] is True
    assert current["ws_long"]["model_version"]["id"] == current["ws_long_short"][
        "model_version"
    ]["id"]

    with pytest.MonkeyPatch.context() as patch:
        _use_old_target(patch)
        old = {ws: risk(ws) for ws in ("ws_long", "ws_long_short")}
    assert old["ws_long"]["model_version"]["id"] != current["ws_long"]["model_version"]["id"]
    assert (
        old["ws_long"]["model_version"]["parameters"]["covariance_shrinkage_target"]
        == "own diagonal"
    )
    for ws in old:
        # Same prices, same weights: the same realized volatility.
        assert old[ws]["realized_volatility"]["ewma_volatility"] == pytest.approx(
            current[ws]["realized_volatility"]["ewma_volatility"], rel=1e-12
        )
    # The long/short book misses under the old target: it bites.
    assert old["ws_long_short"]["realized_volatility"]["ratio"] > 1.15
    assert (
        old["ws_long_short"]["total_volatility"]
        > current["ws_long_short"]["total_volatility"]
    )


def test_factor_exposures_ignores_a_risk_version_id(api) -> None:
    client, factory = api
    _import_book(client, _headers())
    with factory.session_scope() as session:
        risk = FactorIntelligenceService(session, workspace_id="x").ensure_risk_model(BOOK_DATE)
    resp = client.get(
        "/v1/portfolios/current/factor-exposures",
        headers=_headers(),
        params={"model_version": risk.id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["model_version"]["name"] == MODEL_NAME
    assert all(e["model_version_id"] != risk.id for e in body["exposures"])


# --------------------------------------------------------------------------
# Scoring holdings against a stored version


@pytest.fixture
def stored(tmp_path: Path):
    factory = SessionFactory(create_engine_from_url(f"sqlite:///{tmp_path / 'stored.db'}"))
    factory.create_all()
    with factory.session_scope() as session:
        svc = FactorIntelligenceService(session, workspace_id="ws")
        version = svc.ensure_risk_model(BOOK_DATE)
        model = svc.load_risk_model(version.id)
        residuals = svc.risk_model_residuals(version.id)
    factory.engine.dispose()
    return model, residuals


def test_a_universe_name_scored_as_an_outsider_reproduces_its_stored_residuals(stored) -> None:
    """Holding exposures standardized with the universe's statistics, and
    residuals against the version's factor returns, give back exactly what the
    regression stored for a universe name."""
    model, stored_residuals = stored
    universe = fixture_universe_exposures(as_of=BOOK_DATE)
    symbols = ["AAPL", "XOM", "NEE"]
    snaps = [holding_snapshot(s, as_of=BOOK_DATE, market_value=1.0) for s in symbols]
    exposures = holding_exposures(snaps, universe).reindex(columns=list(model.covariance.columns))
    returns = prices.load_holding_returns(
        symbols, dates=list(model.factor_returns.index), price_source="fixture", as_of=BOOK_DATE
    ).returns
    returns.index = model.factor_returns.index
    got = residuals_against_factor_returns(
        returns, exposures, model.factor_returns.reindex(columns=exposures.columns)
    )
    for symbol in symbols:
        want = stored_residuals[symbol].to_numpy()
        have = got[symbol].to_numpy()
        assert np.array_equal(np.isnan(want), np.isnan(have))
        ok = ~np.isnan(want)
        assert np.allclose(have[ok], want[ok], atol=1e-12)


def test_etfs_and_unclassified_holdings_have_no_estimated_sector() -> None:
    def snap(symbol, **kw):
        return holding_snapshot(symbol, as_of=BOOK_DATE, market_value=1e6, **kw)

    assert not has_estimated_sector(snap("SPY"))  # ETF, no sector
    assert not has_estimated_sector(snap("GLD"))  # ETF tagged Basic Materials
    assert not has_estimated_sector(snap("ACMEX"))  # synthetic "Unknown"
    assert not has_estimated_sector(snap("ZZETF", asset_type="etf"))
    assert has_estimated_sector(snap("AAPL"))
    assert has_estimated_sector(snap("NEWIPO"))  # Technology, outside the universe


def _book(*positions, cash=0.0) -> Portfolio:
    return Portfolio(
        as_of=BOOK_DATE,
        cash=cash,
        positions=[Position(symbol=s, quantity=q, current_price=p) for s, q, p in positions],
    )


def _realized_vol(symbol: str, model) -> float:
    """The symbol's EWMA volatility (the covariance half-life), annualized, on
    the version's own dates and price source."""
    r = (
        prices.load_holding_returns(
            [symbol],
            dates=list(model.factor_returns.index),
            price_source=model.price_source,
            as_of=BOOK_DATE,
        )
        .returns[symbol]
        .to_numpy(dtype=float)
    )
    ok = np.isfinite(r)
    w = ewma_weights(
        len(r), float(model.version.estimation_parameters["covariance_half_life_days"])
    )
    return math.sqrt(np.sum(w[ok] * r[ok] ** 2) / np.sum(w[ok]) * 252)


def test_etf_is_modeled_through_a_market_beta_and_style_exposures(stored) -> None:
    """No sector factor of its own: the ETF's sector exposures are its market
    beta times the universe's cap shares, and its exposures are estimated from
    its returns."""
    model, _ = stored
    codes = [str(c) for c in model.covariance.columns]
    market = dict(
        zip(
            codes,
            market_portfolio_exposures(fixture_universe_exposures(as_of=BOOK_DATE), codes),
            strict=True,
        )
    )
    sectors = [c for c in codes if c.startswith("SECTOR_")]
    assert sum(market[c] for c in sectors) == pytest.approx(1.0)

    report = portfolio_factor_risk(
        _book(("SPY", 10, 500.0)), model, workspace_id="ws", portfolio_id="current"
    )
    (h,) = report.holding_contributions
    assert h.exposure_method == EXPOSURES_FROM_RETURNS
    by_code = {c.factor_code: c.exposure for c in report.factor_contributions}
    beta = sum(by_code[c] for c in sectors)
    assert 0.5 < beta < 1.5  # an index fund moves with the market
    for c in sectors:
        assert by_code[c] == pytest.approx(beta * market[c], rel=1e-9, abs=1e-15)
    assert report.reconciled
    assert RETURNS_BASED_EXPOSURES_DISCLOSURE in report.disclosures


@pytest.mark.parametrize("symbol", ["SPY", "GLD", "ACMEX"])
def test_returns_based_holdings_model_close_to_their_realized_volatility(stored, symbol) -> None:
    """A one-holding book of an ETF or an unclassified name: modeled volatility
    stays near the holding's own realized (EWMA) volatility, rather than
    adding a spurious style bet to both its factor and its specific risk."""
    model, _ = stored
    asset = "stock" if symbol == "ACMEX" else "etf"
    book = Portfolio(
        as_of=BOOK_DATE,
        cash=0.0,
        positions=[Position(symbol=symbol, quantity=10, current_price=100.0, asset_type=asset)],
    )
    report = portfolio_factor_risk(book, model, workspace_id="ws", portfolio_id="current")
    (h,) = report.holding_contributions
    assert h.exposure_method == EXPOSURES_FROM_RETURNS
    realized = _realized_vol(symbol, model)
    assert 0.85 * realized < report.total_volatility < 1.15 * realized
    assert h.specific_volatility < report.total_volatility
    assert report.reconciled


def test_time_series_exposures_recover_a_planted_market_beta_and_style_loading() -> None:
    rng = np.random.default_rng(7)
    days = 400
    codes = ["SECTOR_A", "SECTOR_B", "MARKET", "SIZE"]
    F = pd.DataFrame(rng.normal(0, 0.01, size=(days, 4)), columns=codes)
    market = np.array([0.6, 0.4, 0.1, 0.0])
    r = 0.9 * (F.to_numpy() @ market) + 0.5 * F["SIZE"].to_numpy() + rng.normal(0, 0.002, days)
    r[:30] = np.nan  # a later listing
    F.iloc[100, 1] = np.nan  # a skipped day
    x, used = time_series_exposures(r, F, market, half_life=90.0, min_observations=60)
    assert used == days - 31
    assert x[0] == pytest.approx(0.9 * 0.6, abs=0.03)
    assert x[1] == pytest.approx(0.9 * 0.4, abs=0.03)
    assert x[0] / x[1] == pytest.approx(0.6 / 0.4)  # no sector of its own
    assert x[3] == pytest.approx(0.5, abs=0.03)

    short = np.full(days, np.nan)
    short[-50:] = r[-50:]
    assert time_series_exposures(short, F, market, half_life=90.0, min_observations=60) == (
        None,
        50,
    )


def test_a_classified_outside_name_keeps_fundamentals_based_exposures(stored) -> None:
    """A stock outside the universe with an estimated sector (NEWIPO,
    Technology; given a full history here) keeps exposures from its
    fundamentals, standardized with the universe's statistics."""
    model, _ = stored

    def full_history(symbols, *, dates, price_source, as_of):
        loaded = prices.load_holding_returns(
            ["MSFT"], dates=dates, price_source=price_source, as_of=as_of
        )
        return prices.HoldingReturns(
            returns=loaded.returns.rename(columns={"MSFT": "NEWIPO"}),
            symbol_source={"NEWIPO": loaded.symbol_source["MSFT"]},
            observations={"NEWIPO": loaded.observations["MSFT"]},
            price_source=price_source,
        )

    report = portfolio_factor_risk(
        _book(("NEE", 10, 70.0), ("NEWIPO", 10, 30.0)),
        model,
        workspace_id="ws",
        portfolio_id="current",
        load_returns=full_history,
    )
    methods = {h.symbol: h.exposure_method for h in report.holding_contributions}
    assert methods == {"NEE": EXPOSURES_FROM_MODEL, "NEWIPO": EXPOSURES_FROM_FUNDAMENTALS}
    by_code = {c.factor_code: c.exposure for c in report.factor_contributions}
    w = {h.symbol: h.portfolio_weight for h in report.holding_contributions}
    assert by_code["SECTOR_TECHNOLOGY"] == pytest.approx(w["NEWIPO"])
    assert RETURNS_BASED_EXPOSURES_DISCLOSURE not in report.disclosures


def test_a_holding_whose_live_fetch_fails_is_unmodeled_never_synthetic(stored) -> None:
    model, _ = stored
    calls = []

    def live_loader(symbols, *, dates, price_source, as_of):
        calls.append((tuple(symbols), price_source))
        frame = pd.DataFrame(np.nan, index=pd.to_datetime(dates), columns=list(symbols))
        return prices.HoldingReturns(
            returns=frame,
            symbol_source=dict.fromkeys(symbols, "none"),
            observations=dict.fromkeys(symbols, 0),
            price_source=price_source,
        )

    report = portfolio_factor_risk(
        _book(("AAPL", 10, 200.0), ("ACMEX", 10, 40.0), cash=100.0),
        model,
        workspace_id="ws",
        portfolio_id="current",
        load_returns=live_loader,
    )
    # The holdings are fetched once, from the version's source.
    assert calls == [(("AAPL", "ACMEX"), model.price_source)]
    # A universe name's model does not depend on its fetch; the outside name
    # with no prices is unmodeled.
    assert [h.symbol for h in report.holding_contributions] == ["AAPL"]
    (u,) = report.unmodeled
    assert (u.symbol, u.reason) == ("ACMEX", NO_PRICES)
    assert u.weight == pytest.approx(400.0 / 2500.0)
    assert report.coverage == pytest.approx(2000.0 / 2400.0)
    # With no returns for AAPL either, there is no realized number, and it says why.
    realized = report.realized_volatility
    assert realized.ewma_volatility is None and realized.ratio is None
    assert realized.days_used == 0
    assert realized.symbols == ["AAPL"]
    assert "at least 60 needed" in realized.detail
    assert report.total_volatility > 0


def test_load_holding_returns_live_lands_returns_on_the_models_dates(monkeypatch) -> None:
    days = pd.bdate_range(end="2026-11-27", periods=6)
    closes = pd.DataFrame(
        {"Date": days.strftime("%Y-%m-%d"), "Close": [100.0, 101.0, 99.0, 102.0, 103.0, 104.0]}
    )

    def fake(symbol, curr_date):
        if symbol == "BROKEN":
            raise RuntimeError("Yahoo said no")
        return closes

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", fake)
    model_dates = [d.strftime("%Y-%m-%d") for d in days[1:]]
    got = prices.load_holding_returns(
        ["OK", "BROKEN"], dates=model_dates, price_source="live", as_of="2026-11-27"
    )
    assert got.symbol_source == {"OK": "live", "BROKEN": "none"}
    assert got.observations == {"OK": 5, "BROKEN": 0}
    assert got.returns["BROKEN"].isna().all()
    assert got.returns["OK"].iloc[0] == pytest.approx(0.01)
    assert got.returns["OK"].iloc[-1] == pytest.approx(104.0 / 103.0 - 1)


def test_load_holding_returns_fixture_matches_the_models_prices() -> None:
    history = prices.load_price_history(["SPY"], as_of=BOOK_DATE, source="fixture")
    dates = [d.strftime("%Y-%m-%d") for d in history.returns.index]
    got = prices.load_holding_returns(
        ["SPY", "AAPL"], dates=dates, price_source="fixture", as_of=BOOK_DATE
    )
    for symbol in ("SPY", "AAPL"):
        assert np.allclose(
            got.returns[symbol].to_numpy(), history.returns[symbol].to_numpy(), equal_nan=True
        )


def test_risk_version_data_cutoff_is_the_last_price_date(tmp_path: Path) -> None:
    factory = SessionFactory(create_engine_from_url(f"sqlite:///{tmp_path / 'cutoff.db'}"))
    factory.create_all()
    with factory.session_scope() as session:
        version = FactorIntelligenceService(session, workspace_id="ws").ensure_risk_model(
            "2026-11-28"  # a Saturday: prices end on Friday
        )
    factory.engine.dispose()
    assert version.effective_date == "2026-11-28"
    assert version.data_cutoff == "2026-11-27"


def test_decomposition_rejects_non_finite_unmodeled_weights() -> None:
    with pytest.raises(ValueError, match="unmodeled_weights"):
        decompose_portfolio_risk([0.5], [[1.0]], [[0.04]], [0.01], unmodeled_weights=[math.nan])
    with pytest.raises(ValueError, match="unmodeled_weights"):
        decompose_portfolio_risk(
            [0.5], [[1.0]], [[0.04]], [0.01], unmodeled_weights={"X": math.inf}
        )
