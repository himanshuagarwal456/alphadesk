"""Batch 1 Portfolio Factor Intelligence tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tradingagents.factor_intelligence.catalog import (
    MODEL_VERSION,
    NEUTRALIZE,
    active_model_version,
)
from tradingagents.factor_intelligence.characteristics import (
    compute_characteristics,
    standardize,
    winsorize,
)
from tradingagents.factor_intelligence.exposures import (
    aggregate_portfolio_exposures,
    build_security_exposures,
    fit_exposure_standardization,
    fit_neutralization,
)
from tradingagents.factor_intelligence.fixtures import fixture_universe
from tradingagents.portfolio.schemas import Portfolio, Position

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient

from tradingagents.api.app import create_app


def test_characteristics_and_standardization_are_deterministic() -> None:
    snaps = fixture_universe(["AAPL", "AMD", "JPM", "XOM"], as_of="2026-07-21")
    model = active_model_version(as_of="2026-07-21")
    chars = compute_characteristics(snaps[0], model_version_id=model.id or "m")
    assert any(c.descriptor_code == "LOG_MARKET_CAP" and c.raw_value for c in chars)

    values = [10.0, 11.0, 12.0, 1000.0, 9.0, 10.5, 11.5, 10.2, 10.1, 10.3]
    clipped = winsorize(values, pct=0.10)
    assert max(v for v in clipped if v is not None) < 1000.0
    z = standardize(clipped)
    assert abs(sum(v for v in z if v is not None)) < 1e-8


def test_security_and_portfolio_exposures_reconcile() -> None:
    as_of = "2026-07-21"
    snaps = fixture_universe(
        ["AAPL", "MSFT", "AMD", "NVDA", "JPM", "XOM", "NEE", "SPY"], as_of=as_of
    )
    model = active_model_version(as_of=as_of)
    sec = build_security_exposures(snaps, model=model)
    assert sec
    assert any(e.factor_code == "MOMENTUM" for e in sec)
    assert any(e.factor_code == "SECTOR_TECHNOLOGY" and e.normalized_exposure == 1.0 for e in sec)

    book = Portfolio(
        as_of=as_of,
        positions=[
            Position(symbol="AAPL", quantity=10, current_price=200),
            Position(symbol="AMD", quantity=20, current_price=160),
            Position(symbol="JPM", quantity=5, current_price=200),
        ],
    )
    portfolio_secs = [e for e in sec if e.symbol in {"AAPL", "AMD", "JPM"}]
    exposures, coverage, unmodeled = aggregate_portfolio_exposures(
        portfolio=book,
        security_exposures=portfolio_secs,
        model=model,
        workspace_id="ws_test",
        portfolio_id="current",
        effective_date=as_of,
    )
    assert coverage == pytest.approx(1.0)
    assert unmodeled == []
    by_code = {e.factor_code: e.portfolio_exposure for e in exposures}
    assert "MARKET" in by_code
    assert "SIZE" in by_code
    # Tech overweight expected from AAPL+AMD
    assert by_code.get("SECTOR_TECHNOLOGY", 0) > by_code.get("SECTOR_FINANCIALS", 0)


def _unneutralized(model):
    params = {**model.estimation_parameters, "neutralize": {}}
    return model.model_copy(update={"estimation_parameters": params})


def _by_symbol(exposures, code: str) -> dict[str, float]:
    return {e.symbol: e.normalized_exposure for e in exposures if e.factor_code == code}


def test_batch1_model_1_1_0_records_the_liquidity_neutralization() -> None:
    model = active_model_version(as_of="2026-07-21")
    assert model.version == MODEL_VERSION == "1.1.0"
    assert NEUTRALIZE == {"LIQUIDITY": "SIZE"}
    assert model.estimation_parameters["neutralize"] == {"LIQUIDITY": "SIZE"}
    liquidity = next(f for f in model.factor_definitions if f.code == "LIQUIDITY")
    assert "neutralized against Size" in liquidity.description


def test_fit_neutralization_is_an_equal_weighted_ols_with_intercept() -> None:
    against = [-2.0, -1.0, 0.0, 1.0, 2.0, 3.0]
    noise = [0.1, -0.2, 0.0, 0.3, -0.1, -0.1]
    scores = [1.0 + 0.5 * a + e for a, e in zip(against, noise, strict=True)]
    fit = fit_neutralization("LIQUIDITY", "SIZE", scores, against)
    slope, intercept = np.polyfit(against, scores, 1)
    assert fit.applied and fit.names == 6
    assert fit.slope == pytest.approx(slope)
    assert fit.intercept == pytest.approx(intercept)
    resid = np.array(scores) - intercept - slope * np.array(against)
    assert fit.residual_moments == pytest.approx((0.0, resid.std(ddof=0)), abs=1e-12)
    out = [fit.neutralize(s, a) for s, a in zip(scores, against, strict=True)]
    assert np.allclose(out, resid / resid.std(ddof=0))
    assert abs(np.corrcoef(out, against)[0, 1]) < 1e-12

    # A constant ``against`` explains nothing: the score is only re-z-scored.
    flat = fit_neutralization("LIQUIDITY", "SIZE", scores, [1.0] * 6)
    assert flat.slope == 0.0 and flat.intercept == pytest.approx(np.mean(scores))

    # Below five names nothing is fitted, the reason is recorded, and scores
    # pass through unchanged.
    few = fit_neutralization("LIQUIDITY", "SIZE", scores[:4], against[:4])
    assert not few.applied and few.names == 4
    assert few.slope is None and few.intercept is None and few.residual_moments is None
    assert "4 names" in few.skipped_reason and "fewer than 5" in few.skipped_reason
    assert few.neutralize(0.7, 3.0) == 0.7
    with pytest.raises(ValueError):
        fit_neutralization("LIQUIDITY", "SIZE", scores, against[:5])


def test_below_five_names_liquidity_is_not_neutralized_and_that_is_recorded() -> None:
    as_of = "2026-07-21"
    model = active_model_version(as_of=as_of)
    four = fixture_universe(["AAPL", "AMD", "JPM", "XOM"], as_of=as_of)
    (fit,) = fit_exposure_standardization(four, model=model).neutralizations
    assert (fit.factor, fit.against, fit.names, fit.applied) == ("LIQUIDITY", "SIZE", 4, False)
    assert "fewer than 5" in fit.skipped_reason
    assert _by_symbol(build_security_exposures(four, model=model), "LIQUIDITY") == _by_symbol(
        build_security_exposures(four, model=_unneutralized(model)), "LIQUIDITY"
    )

    # Five names (the winsorizing minimum too): neutralized over them.
    five = fixture_universe(["AAPL", "AMD", "JPM", "XOM", "NEE"], as_of=as_of)
    (fit,) = fit_exposure_standardization(five, model=model).neutralizations
    assert fit.applied and fit.names == 5
    exposures = build_security_exposures(five, model=model)
    liquidity = _by_symbol(exposures, "LIQUIDITY")
    size = _by_symbol(exposures, "SIZE")
    symbols = [s.symbol for s in five]
    assert abs(np.corrcoef([liquidity[s] for s in symbols], [size[s] for s in symbols])[0, 1]) < 1e-9
    assert liquidity != _by_symbol(
        build_security_exposures(five, model=_unneutralized(model)), "LIQUIDITY"
    )


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(database_url=f"sqlite:///{tmp_path / 'fi.db'}"))


def _headers(workspace: str = "ws_fi") -> dict[str, str]:
    return {"X-Workspace-Id": workspace}


@pytest.mark.server
def test_factor_model_and_portfolio_exposure_api(client: TestClient) -> None:
    factors = client.get("/v1/factor-models/factors", headers=_headers())
    assert factors.status_code == 200, factors.text
    codes = {f["code"] for f in factors.json()}
    assert {"SIZE", "VALUE", "GROWTH", "MOMENTUM", "QUALITY"}.issubset(codes)

    models = client.get("/v1/factor-models", headers=_headers())
    assert models.status_code == 200
    assert models.json()
    version_id = models.json()[0]["id"]
    got = client.get(f"/v1/factor-models/{version_id}", headers=_headers())
    assert got.status_code == 200

    missing = client.get("/v1/portfolios/current/factor-exposures", headers=_headers())
    assert missing.status_code == 404

    # Create current book
    save = client.post(
        "/v1/portfolios",
        headers=_headers(),
        json={
            "activate": True,
            "portfolio": {
                "as_of": "2026-07-21",
                "base_currency": "USD",
                "positions": [
                    {"symbol": "AAPL", "quantity": 10, "current_price": 200},
                    {"symbol": "AMD", "quantity": 15, "current_price": 160},
                    {"symbol": "NEE", "quantity": 40, "current_price": 75},
                ],
            },
        },
    )
    assert save.status_code in {200, 201}, save.text

    report = client.get("/v1/portfolios/current/factor-exposures", headers=_headers())
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["coverage"] > 0
    assert body["exposures"]
    assert "AlphaDesk" in body["methodology_note"]
    assert any(e["factor_code"] == "MOMENTUM" for e in body["exposures"])
    assert body["security_exposures"]
