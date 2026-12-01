"""Batch 2 risk model: factor covariance (§10), specific risk (§11) and the
§23 validation checks.

Fixture prices only; no test here touches the network.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pandas as pd
import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices
from tradingagents.factor_intelligence.covariance import (
    ANNUALIZATION,
    DEFAULT_COVARIANCE_HALF_LIFE,
    DEFAULT_SHRINKAGE,
    SHRINKAGE_TARGET,
    estimate_factor_covariance,
    ewma_weights,
)
from tradingagents.factor_intelligence.factor_returns import (
    estimate_universe_factor_returns,
    fixture_universe_exposures,
)
from tradingagents.factor_intelligence.fixtures import SHORT_HISTORY_FIXTURES
from tradingagents.factor_intelligence.specific_risk import (
    DEFAULT_FULL_CONFIDENCE_OBSERVATIONS,
    DEFAULT_MIN_OBSERVATIONS,
    DEFAULT_SPECIFIC_HALF_LIFE,
    ESTIMATED,
    INSUFFICIENT_HISTORY,
    ShrinkageTargets,
    estimate_specific_risk,
    estimate_universe_specific_risk,
    sectors_from_exposures,
)
from tradingagents.factor_intelligence.universe import (
    ESTIMATED_SECTOR_CODES,
    ESTIMATION_UNIVERSE,
    UNIVERSE_SECTOR,
)
from tradingagents.factor_intelligence.validation import (
    DEFAULT_THRESHOLDS,
    ValidationThresholds,
    covariance_checks,
    covariance_matrix_checks,
    regression_checks,
    specific_risk_checks,
    validate_risk_model,
)

AS_OF = "2026-11-27"
UNIVERSE = list(ESTIMATION_UNIVERSE)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


@pytest.fixture(scope="module")
def universe():
    return fixture_universe_exposures(as_of=AS_OF)


@pytest.fixture(scope="module")
def planted():
    return prices.synthetic_returns(UNIVERSE, as_of=AS_OF)


@pytest.fixture(scope="module")
def estimate(universe, planted):
    return estimate_universe_factor_returns(planted.returns, universe)


@pytest.fixture(scope="module")
def covariance(estimate):
    return estimate_factor_covariance(estimate.factor_returns_frame())


@pytest.fixture(scope="module")
def specific(estimate, universe):
    return estimate_universe_specific_risk(estimate, universe)


def _fixture_matrix(covariance) -> np.ndarray:
    return covariance.matrix.copy()


# --------------------------------------------------------------------------
# Factor covariance (§10)


def test_covariance_defaults_are_recorded(covariance) -> None:
    assert DEFAULT_COVARIANCE_HALF_LIFE == 90
    assert DEFAULT_SHRINKAGE == 0.1
    assert ANNUALIZATION == 252
    p = covariance.parameters
    assert p["covariance_half_life_days"] == 90
    assert p["covariance_shrinkage"] == 0.1
    assert SHRINKAGE_TARGET == "equal-weighted window covariance"
    assert p["covariance_shrinkage_target"] == "equal-weighted window covariance"
    assert p["annualization"] == 252


def test_ewma_weights_halve_every_half_life() -> None:
    w = ewma_weights(181, 90)
    assert w[-1] == 1.0
    assert w[-91] == pytest.approx(0.5)
    assert w[0] == pytest.approx(0.25)
    assert np.all(np.diff(w) > 0)


def test_equal_weights_and_no_shrinkage_give_the_sample_covariance() -> None:
    rng = np.random.default_rng(3)
    R = rng.normal(0.0, 0.01, (300, 4))
    est = estimate_factor_covariance(R, half_life=1e15, shrinkage=0.0)
    assert np.allclose(est.matrix, np.cov(R, rowvar=False) * 252, rtol=1e-9, atol=0)


def test_ewma_covariance_matches_a_direct_computation() -> None:
    rng = np.random.default_rng(4)
    R = rng.normal(0.0, 0.01, (200, 3))
    est = estimate_factor_covariance(R, half_life=30, shrinkage=0.0, annualization=1)
    w = 0.5 ** (np.arange(199, -1, -1) / 30)
    mu = (w[:, None] * R).sum(axis=0) / w.sum()
    D = R - mu
    expected = (D.T * w) @ D / (w.sum() - (w**2).sum() / w.sum())
    assert np.allclose(est.matrix, expected, rtol=1e-12, atol=0)
    # Recent days weigh more: a shock in the last month moves it more than
    # the same shock a year earlier.
    late, early = R.copy(), R.copy()
    late[-5, 0] += 0.1
    early[-150, 0] += 0.1
    var = lambda x: estimate_factor_covariance(x, half_life=30, shrinkage=0.0).matrix[0, 0]  # noqa: E731
    assert var(late) > var(early) > var(R)


def _planted_pair(rho: float = 0.9, vols=(0.21, 0.24), days: int = 504, seed: int = 5):
    """Two daily factor returns with correlation ``rho`` and the given annual vols."""
    daily = np.asarray(vols) / math.sqrt(252)
    cov = np.outer(daily, daily) * np.array([[1.0, rho], [rho, 1.0]])
    z = np.random.default_rng(seed).standard_normal((days, 2))
    return z @ np.linalg.cholesky(cov).T


def test_shrinkage_mixes_the_ewma_and_equal_weighted_covariances() -> None:
    rng = np.random.default_rng(5)
    common = rng.normal(0, 0.01, 400)
    # Volatility rises through the window, so EWMA and equal weights differ.
    scale = np.linspace(0.5, 1.5, 400)[:, None]
    R = np.column_stack([common + rng.normal(0, 0.005, 400) for _ in range(3)]) * scale
    equal = np.cov(R, rowvar=False, ddof=1) * 252
    est = estimate_factor_covariance(R)
    S, C = est.sample_matrix, est.matrix
    assert not np.allclose(S, equal, rtol=0.05)
    assert np.allclose(C, 0.9 * S + 0.1 * equal, rtol=1e-12)
    # δ = 0 is the EWMA covariance, δ = 1 the equal-weighted one; the EWMA
    # matrix is reported unshrunk either way.
    none = estimate_factor_covariance(R, shrinkage=0.0)
    assert np.allclose(none.matrix, S, rtol=1e-12, atol=0)
    assert np.allclose(none.sample_matrix, S, rtol=1e-12, atol=0)
    full = estimate_factor_covariance(R, shrinkage=1.0)
    assert np.allclose(full.matrix, equal, rtol=1e-12, atol=0)
    assert np.allclose(full.sample_matrix, S, rtol=1e-12, atol=0)


def test_shrinkage_keeps_a_strong_correlation() -> None:
    R = _planted_pair(rho=0.9)
    est = estimate_factor_covariance(R)
    corr = est.correlation_frame().to_numpy()
    assert np.allclose(corr, corr.T)
    assert corr[0, 1] >= 0.85
    # The old own-diagonal target cut it by δ.
    S = est.sample_matrix
    sample_corr = S[0, 1] / math.sqrt(S[0, 0] * S[1, 1])
    assert corr[0, 1] == pytest.approx(sample_corr, abs=0.02)


def test_a_book_hedged_across_correlated_factors_models_near_its_realized_vol() -> None:
    # Live-sized SIZE / LIQUIDITY: daily returns correlated 0.9, annual vols
    # about 21% and 24%, and a large-cap book short SIZE and long LIQUIDITY.
    R = _planted_pair(rho=0.9, vols=(0.21, 0.24))
    x = np.array([-1.25, 1.17])
    book = R @ x

    w = ewma_weights(len(book), DEFAULT_COVARIANCE_HALF_LIFE)
    mean = w @ book / w.sum()
    realized = math.sqrt(
        w @ (book - mean) ** 2 / (w.sum() - (w**2).sum() / w.sum()) * 252
    )

    est = estimate_factor_covariance(R)
    predicted = math.sqrt(x @ est.matrix @ x)
    assert predicted / realized == pytest.approx(1.0, abs=0.15)

    # Shrinking toward the own diagonal, as before, reads it far too high.
    S = est.sample_matrix
    old = (1 - DEFAULT_SHRINKAGE) * S + DEFAULT_SHRINKAGE * np.diag(np.diag(S))
    assert math.sqrt(x @ old @ x) / realized > 1.15


def test_annualization_scales_by_252() -> None:
    rng = np.random.default_rng(6)
    R = rng.normal(0, 0.01, (250, 2))
    daily = estimate_factor_covariance(R, annualization=1).matrix
    assert np.allclose(estimate_factor_covariance(R).matrix, daily * 252, rtol=1e-12)


def test_factor_without_returns_is_excluded_and_skipped_days_left_out(covariance) -> None:
    assert covariance.factor_codes == tuple(prices.PLANTED_FACTOR_CODES)
    assert [e.code for e in covariance.excluded_factors] == ["SECTOR_OTHER"]
    assert covariance.observation_count == 504
    assert covariance.last_date == "2026-11-27"
    # A skipped day (all NaN) and a day one factor was dropped are left out
    # whole; the result is the covariance of the remaining days.
    rng = np.random.default_rng(7)
    R = rng.normal(0, 0.01, (120, 3))
    gappy = R.copy()
    gappy[10, :] = np.nan
    gappy[50, 1] = np.nan
    est = estimate_factor_covariance(gappy)
    assert est.observation_count == 118
    w = ewma_weights(120, 90)
    keep = np.ones(120, dtype=bool)
    keep[[10, 50]] = False
    X, wk = R[keep], w[keep]
    mu = wk @ X / wk.sum()
    D = X - mu
    S = (D.T * wk) @ D / (wk.sum() - (wk**2).sum() / wk.sum()) * 252
    # The target uses the same days: the left-out ones are not in it either.
    equal = np.cov(X, rowvar=False, ddof=1) * 252
    expected = 0.9 * S + 0.1 * equal
    assert np.allclose(est.matrix, expected, rtol=1e-12)


def test_fixture_covariance_tracks_the_planted_factor_vols(planted) -> None:
    # On the planted factor returns themselves, EWMA vols land near the
    # vols they were drawn with.
    est = estimate_factor_covariance(planted.factor_returns)
    vols = est.volatility_series()
    for code in prices.STYLE_FACTOR_CODES:
        truth = prices._STYLE_DAILY_VOL[code] * math.sqrt(252)
        assert vols[code] == pytest.approx(truth, rel=0.15), code
    sector_truth = math.hypot(prices._COMMON_DAILY_VOL, prices._SECTOR_DAILY_VOL) * math.sqrt(252)
    for code in ESTIMATED_SECTOR_CODES:
        assert vols[code] == pytest.approx(sector_truth, rel=0.15), code


def test_covariance_refuses_bad_inputs() -> None:
    R = np.zeros((10, 2))
    with pytest.raises(ValueError, match="half_life"):
        estimate_factor_covariance(R, half_life=0)
    with pytest.raises(ValueError, match="shrinkage"):
        estimate_factor_covariance(R, shrinkage=1.5)
    with pytest.raises(ValueError, match="at least 2"):
        estimate_factor_covariance(np.array([[0.01, 0.02], [np.nan, 0.0]]))
    with pytest.raises(ValueError, match="no factor"):
        estimate_factor_covariance(np.full((5, 2), np.nan))
    with pytest.raises(ValueError, match="labels"):
        estimate_factor_covariance(R, factor_codes=["A"])


# --------------------------------------------------------------------------
# Specific risk (§11)


def test_regression_reports_each_names_leverage(universe, estimate) -> None:
    H = estimate.leverage
    assert H.shape == estimate.residuals.shape
    assert np.isfinite(H).all()
    assert ((H > 0) & (H < 1)).all()
    # The hat matrix's trace is the number of factors fitted that day.
    k = int((universe.matrix != 0).any(axis=0).sum())
    assert np.allclose(H.sum(axis=1), k)
    # Heavily weighted names are fitted most closely.
    lev = estimate.leverage_frame().iloc[-1]
    caps = pd.Series(universe.market_caps, index=UNIVERSE)
    assert lev.rank().corr(caps.rank()) > 0.5


def test_specific_risk_defaults_are_recorded(specific) -> None:
    assert DEFAULT_SPECIFIC_HALF_LIFE == 180
    assert DEFAULT_MIN_OBSERVATIONS == 60
    assert DEFAULT_FULL_CONFIDENCE_OBSERVATIONS == 252
    p = specific.parameters
    assert p["specific_half_life_days"] == 180
    assert p["specific_min_observations"] == 60
    assert p["specific_full_confidence_observations"] == 252
    assert p["annualization"] == 252
    assert "1 - h_ii" in p["specific_leverage_correction"]


def test_estimator_recovers_planted_specific_vols_from_the_planted_noise(planted) -> None:
    # Fed slice 1's planted specific returns, every name's specific vol is
    # within 20% of the vol it was drawn with.
    est = estimate_specific_risk(planted.specific_returns, [UNIVERSE_SECTOR[s] for s in UNIVERSE])
    ratio = est.volatility_series() / planted.annual_specific_vols
    assert ratio.notna().all()
    assert ((ratio - 1).abs() <= 0.2).all(), ratio.sort_values()


def test_specific_risk_from_regression_residuals_recovers_planted_vols(
    planted, universe, estimate, specific
) -> None:
    truth = planted.annual_specific_vols
    vols = specific.volatility_series()
    assert all(s.status == ESTIMATED for s in specific.securities)
    ratio = vols / truth
    # Cross-section: the typical name, and a cap-weighted book's specific
    # vol, are both within 20% of the planted truth.
    assert abs(float(ratio.median()) - 1) <= 0.2
    w = pd.Series(universe.market_caps / universe.market_caps.sum(), index=UNIVERSE)
    book = math.sqrt(float((w**2 * vols**2).sum())) / math.sqrt(float((w**2 * truth**2).sum()))
    assert abs(book - 1) <= 0.2
    # Without the leverage correction the regression's absorption of big caps'
    # own noise shows: that book's specific vol comes out far too low.
    raw = estimate_specific_risk(estimate.residuals, [None] * 50, symbols=UNIVERSE)
    raw_vols = raw.volatility_series()
    raw_book = math.sqrt(float((w**2 * raw_vols**2).sum())) / math.sqrt(
        float((w**2 * truth**2).sum())
    )
    assert raw_book < 0.8
    assert (vols >= raw_vols).all()


def test_leverage_correction_divides_squared_residuals_by_one_minus_h() -> None:
    rng = np.random.default_rng(8)
    E = rng.normal(0, 0.01, (300, 3))
    H = np.tile([0.0, 0.5, 0.75], (300, 1))
    plain = estimate_specific_risk(E, ["S"] * 3)
    corrected = estimate_specific_risk(E, ["S"] * 3, leverage=H)
    p = [s.ewma_variance for s in plain.securities]
    c = [s.ewma_variance for s in corrected.securities]
    assert c == pytest.approx([p[0], p[1] / 0.5, p[2] / 0.25], rel=1e-12)
    # A day where the fit absorbs nearly all of a name's return is not counted.
    H2 = H.copy()
    H2[:250, 0] = 0.995
    dropped = estimate_specific_risk(E, ["S"] * 3, leverage=H2)
    assert dropped.securities[0].observation_count == 50
    assert dropped.securities[0].status == INSUFFICIENT_HISTORY
    with pytest.raises(ValueError, match="shape"):
        estimate_specific_risk(E, ["S"] * 3, leverage=H[:, :2])


def test_ewma_specific_variance_matches_a_direct_computation() -> None:
    rng = np.random.default_rng(9)
    E = rng.normal(0, 0.02, (400, 1))
    est = estimate_specific_risk(E, ["S"])
    w = 0.5 ** (np.arange(399, -1, -1) / 180)
    daily = float(np.sum(w * E[:, 0] ** 2) / w.sum())
    sec = est.securities[0]
    assert sec.confidence == 1.0
    assert sec.specific_variance == pytest.approx(daily * 252, rel=1e-12)
    assert sec.specific_volatility == pytest.approx(math.sqrt(daily * 252), rel=1e-12)
    assert sec.observation_count == 400


def test_fewer_than_60_observations_is_insufficient_history(planted, universe, estimate) -> None:
    E = np.full((504, 2), np.nan)
    E[-59:, 0] = 0.01
    E[-60:, 1] = 0.01
    est = estimate_specific_risk(E, ["S", "S"], symbols=["A", "B"])
    a, b = est.securities
    assert a.status == INSUFFICIENT_HISTORY
    assert a.observation_count == 59
    assert a.specific_variance is None and a.specific_volatility is None
    assert "fewer than the minimum 60" in a.reason
    assert b.status == ESTIMATED and b.observation_count == 60
    # The short-history fixture (NEWIPO, 40 returns) gets no estimate either.
    assert SHORT_HISTORY_FIXTURES["NEWIPO"] < 60
    newipo = prices.synthetic_returns(["NEWIPO"], as_of=AS_OF).specific_returns
    est = estimate_specific_risk(newipo, [None])
    assert est.securities[0].status == INSUFFICIENT_HISTORY
    assert est.securities[0].observation_count == SHORT_HISTORY_FIXTURES["NEWIPO"]


def test_low_confidence_estimate_shrinks_toward_the_sector_median() -> None:
    n = 504
    rng = np.random.default_rng(10)
    E = np.full((n, 5), np.nan)
    for j, vol in enumerate([0.01, 0.02, 0.03, 0.05]):
        E[:, j] = rng.normal(0, vol, n)
    E[-126:, 4] = rng.normal(0, 0.04, 126)  # half a year of history
    sectors = ["X", "X", "X", "Y", "X"]
    est = estimate_specific_risk(E, sectors)
    raw = [s.ewma_variance for s in est.securities]
    young = est.securities[4]
    assert young.confidence == pytest.approx(0.5)
    sector_median = float(np.median([raw[0], raw[1], raw[2], raw[4]]))
    assert young.shrinkage_target == pytest.approx(sector_median, rel=1e-12)
    assert young.shrinkage_target_source == "sector_median"
    assert young.specific_variance == pytest.approx(
        0.5 * raw[4] + 0.5 * sector_median, rel=1e-12
    )
    # Full confidence: no shrinkage at all.
    for s in est.securities[:4]:
        assert s.confidence == 1.0
        assert s.specific_variance == pytest.approx(s.ewma_variance, rel=1e-12)
    # Confidence = obs / 252, capped at 1.
    assert estimate_specific_risk(E[:, :1][-63:], ["X"]).securities[0].confidence == 0.25


def test_no_sector_shrinks_toward_the_universe_median_and_targets_can_be_given() -> None:
    rng = np.random.default_rng(11)
    E = np.full((300, 3), np.nan)
    E[:, 0] = rng.normal(0, 0.01, 300)
    E[:, 1] = rng.normal(0, 0.03, 300)
    E[-100:, 2] = rng.normal(0, 0.02, 100)
    est = estimate_specific_risk(E, ["X", "Y", None])
    lonely = est.securities[2]
    assert lonely.shrinkage_target_source == "universe_median"
    overall = float(np.median([s.ewma_variance for s in est.securities]))
    assert lonely.shrinkage_target == pytest.approx(overall, rel=1e-12)
    # A holding outside the universe is shrunk toward the universe's targets.
    targets = ShrinkageTargets(by_sector={"X": 1e-4}, overall=4e-4)
    held = estimate_specific_risk(E[:, 2:], ["X"], targets=targets).securities[0]
    assert held.shrinkage_target == pytest.approx(1e-4 * 252)
    c = 100 / 252
    assert held.specific_variance == pytest.approx(
        c * held.ewma_variance + (1 - c) * 1e-4 * 252, rel=1e-12
    )


def test_universe_sectors_come_from_the_exposures(universe, specific) -> None:
    sectors = sectors_from_exposures(universe.frame())
    assert dict(zip(UNIVERSE, sectors, strict=True)) == UNIVERSE_SECTOR
    assert set(specific.targets.by_sector) == set(ESTIMATED_SECTOR_CODES)
    frame = specific.frame()
    assert list(frame.index) == UNIVERSE
    assert {"specific_volatility", "confidence", "observation_count"} <= set(frame.columns)


# --------------------------------------------------------------------------
# §23 validation


def test_fixture_estimates_pass_every_check(estimate, covariance, specific) -> None:
    report = validate_risk_model(estimate, covariance, specific)
    assert report.passed, [c.to_dict() for c in report.failed]
    names = [c.name for c in report.checks]
    assert names == [
        "regression.mean_observation_count",
        "regression.max_condition_number",
        "regression.mean_r_squared",
        "regression.factor_return_stability",
        "covariance.symmetric",
        "covariance.min_eigenvalue",
        "covariance.positive_diagonal",
        "covariance.condition_number",
        "covariance.factor_volatility",
        "specific_risk.volatility",
    ]
    out = report.to_dict()
    assert out["pass"] is True and out["failed"] == []
    for check in out["checks"]:
        assert {"name", "value", "threshold", "pass"} <= set(check)
    r2 = report.check("regression.mean_r_squared")
    assert r2.threshold is None and 0 < r2.value < 1
    # About 2% of the fixture's days have a factor with |t| > 10, under 5%.
    stability = report.check("regression.factor_return_stability")
    assert 0 < stability.value <= 0.05
    assert stability.threshold == 0.05


def test_thresholds_default_to_the_slice_values() -> None:
    t = DEFAULT_THRESHOLDS.as_dict()
    assert t == {
        "min_mean_observation_count": 40.0,
        "max_regression_condition_number": 1e4,
        "max_abs_t_statistic": 10.0,
        "max_unstable_day_share": 0.05,
        "symmetry_tolerance": 1e-12,
        "min_eigenvalue": -1e-10,
        "max_covariance_condition_number": 1e6,
        "min_factor_volatility": 0.001,
        "max_factor_volatility": 1.0,
        "min_specific_volatility": 0.01,
        "max_specific_volatility": 2.0,
    }


def _failed(report) -> set[str]:
    return {c.name for c in report.failed}


def test_planted_non_psd_matrix_fails_the_psd_check(covariance) -> None:
    vol = 0.2
    corr = np.array([[1.0, 0.9, 0.9], [0.9, 1.0, -0.9], [0.9, -0.9, 1.0]])
    C = corr * vol**2
    report = covariance_matrix_checks(C, ["A", "B", "C"])
    assert np.linalg.eigvalsh(C).min() < 0
    check = report.check("covariance.min_eigenvalue")
    assert not check.passed and check.value < -1e-10
    assert report.check("covariance.symmetric").passed
    assert report.check("covariance.positive_diagonal").passed
    assert report.check("covariance.factor_volatility").passed
    # Same plant inside the fixture matrix.
    M = _fixture_matrix(covariance)
    v = np.sqrt(np.diag(M)[:2])
    M[0, 1] = M[1, 0] = 1.5 * v[0] * v[1]
    planted = covariance_matrix_checks(M, covariance.factor_codes)
    assert "covariance.min_eigenvalue" in _failed(planted)
    assert {"covariance.symmetric", "covariance.positive_diagonal",
            "covariance.factor_volatility"}.isdisjoint(_failed(planted))


def test_zero_diagonal_fails_the_positive_diagonal_check(covariance) -> None:
    M = _fixture_matrix(covariance)
    k = covariance.factor_codes.index("VALUE")
    M[k, :] = 0.0
    M[:, k] = 0.0
    report = covariance_matrix_checks(M, covariance.factor_codes)
    check = report.check("covariance.positive_diagonal")
    assert not check.passed
    assert check.value == 0.0
    assert "VALUE" in check.detail
    assert report.check("covariance.symmetric").passed
    assert report.check("covariance.min_eigenvalue").passed  # still PSD
    assert not report.passed


def test_absurd_factor_vol_fails_the_factor_vol_check(covariance) -> None:
    M = _fixture_matrix(covariance)
    k = covariance.factor_codes.index("MOMENTUM")
    M[k, k] = 4.0  # 200% a year
    report = covariance_matrix_checks(M, covariance.factor_codes)
    assert _failed(report) == {"covariance.factor_volatility"}
    check = report.check("covariance.factor_volatility")
    assert check.value[1] == pytest.approx(2.0)
    assert check.threshold == [0.001, 1.0]
    assert "MOMENTUM" in check.detail
    tiny = _fixture_matrix(covariance)
    tiny[k, :] *= 1e-3
    tiny[:, k] *= 1e-3  # vol of ~0.01%
    assert "covariance.factor_volatility" in _failed(
        covariance_matrix_checks(tiny, covariance.factor_codes)
    )


def test_asymmetric_matrix_fails_the_symmetry_check(covariance) -> None:
    M = _fixture_matrix(covariance)
    M[0, 1] += 1e-9
    report = covariance_matrix_checks(M, covariance.factor_codes)
    assert "covariance.symmetric" in _failed(report)
    assert report.check("covariance.symmetric").value == pytest.approx(1e-9)


def test_ill_conditioned_matrix_fails_the_condition_number_check() -> None:
    # Two factors correlated at 1 - 1e-8: PSD, but λmax / λmin ~ 2e8.
    C = np.array([[0.04, 0.04 * (1 - 1e-8)], [0.04 * (1 - 1e-8), 0.04]])
    report = covariance_matrix_checks(C)
    assert "covariance.condition_number" in _failed(report)
    assert report.check("covariance.min_eigenvalue").passed


def test_absurd_specific_vol_fails_the_specific_vol_check(specific) -> None:
    secs = list(specific.securities)
    secs[0] = dataclasses.replace(secs[0], specific_volatility=3.0, specific_variance=9.0)
    secs[1] = dataclasses.replace(secs[1], specific_volatility=0.001, specific_variance=1e-6)
    bad = dataclasses.replace(specific, securities=tuple(secs))
    report = specific_risk_checks(bad)
    check = report.check("specific_risk.volatility")
    assert not check.passed
    assert check.value == [0.001, 3.0]
    assert check.threshold == [0.01, 2.0]
    assert UNIVERSE[0] in check.detail and UNIVERSE[1] in check.detail
    assert specific_risk_checks(specific).passed
    # Insufficient-history names are not held to the vol range.
    secs = list(specific.securities)
    secs[0] = dataclasses.replace(
        secs[0], status=INSUFFICIENT_HISTORY, specific_volatility=None, specific_variance=None
    )
    assert specific_risk_checks(dataclasses.replace(specific, securities=tuple(secs))).passed


def test_regression_checks_fail_on_planted_problems(estimate) -> None:
    assert regression_checks(estimate).passed
    # Unstable factor returns: |t| > 10 on 6% of days.
    t = estimate.t_statistics.copy()
    t[:31, 0] = 50.0
    unstable = regression_checks(dataclasses.replace(estimate, t_statistics=t))
    assert _failed(unstable) == {"regression.factor_return_stability"}
    assert unstable.check("regression.factor_return_stability").value == pytest.approx(
        len({*range(31)} | set(np.flatnonzero((np.abs(estimate.t_statistics) > 10).any(axis=1))))
        / 504
    )
    # An ill-conditioned day.
    cond = estimate.condition_number.copy()
    cond[100] = 2e4
    assert _failed(regression_checks(dataclasses.replace(estimate, condition_number=cond))) == {
        "regression.max_condition_number"
    }
    # Thin cross-sections.
    obs = np.full_like(estimate.observation_count, 39)
    assert _failed(regression_checks(dataclasses.replace(estimate, observation_count=obs))) == {
        "regression.mean_observation_count"
    }
    # Thresholds are arguments.
    loose = ValidationThresholds(max_regression_condition_number=1e5)
    assert regression_checks(
        dataclasses.replace(estimate, condition_number=cond), loose
    ).passed


def test_nothing_to_measure_fails(estimate, specific) -> None:
    from tradingagents.factor_intelligence.factor_returns import SkippedDay

    n = len(estimate.observation_count)
    none = dataclasses.replace(
        estimate,
        skipped_days=tuple(SkippedDay(i, None, 0, "planted") for i in range(n)),
    )
    report = regression_checks(none)
    assert _failed(report) == {
        "regression.mean_observation_count",
        "regression.max_condition_number",
        "regression.factor_return_stability",
    }
    empty = dataclasses.replace(specific, securities=())
    assert not specific_risk_checks(empty).passed


def test_covariance_checks_take_the_estimate(covariance) -> None:
    report = covariance_checks(covariance)
    assert report.passed
    vols = report.check("covariance.factor_volatility").value
    assert vols[0] == pytest.approx(float(covariance.volatilities.min()))


def test_dropped_days_are_listed_with_their_reason(covariance) -> None:
    assert covariance.dropped_days == ()
    rng = np.random.default_rng(12)
    R = rng.normal(0, 0.01, (60, 3))
    R[5, :] = np.nan
    R[20, 1] = np.nan
    R[30, 2] = np.inf
    dates = [f"d{t}" for t in range(60)]
    est = estimate_factor_covariance(R, factor_codes=["A", "B", "C"], dates=dates)
    assert est.observation_count == 57
    assert [(d.index, d.date) for d in est.dropped_days] == [(5, "d5"), (20, "d20"), (30, "d30")]
    reasons = [d.reason for d in est.dropped_days]
    assert "skipped" in reasons[0]
    assert reasons[1] == "no return for B"
    assert reasons[2] == "non-finite return for C"


def test_failing_reports_serialize_as_strict_json(covariance, estimate, specific) -> None:
    import json

    from tradingagents.factor_intelligence.factor_returns import SkippedDay

    bad = covariance.matrix.copy()
    bad[0, 0] = 0.0  # zero diagonal: infinite condition number
    nothing = dataclasses.replace(
        estimate,
        skipped_days=tuple(
            SkippedDay(i, None, 0, "planted") for i in range(len(estimate.observation_count))
        ),
    )
    report = (
        covariance_matrix_checks(bad, covariance.factor_codes)
        + regression_checks(nothing)
        + specific_risk_checks(dataclasses.replace(specific, securities=()))
    )
    assert not report.passed
    with pytest.raises(ValueError):
        json.dumps(report.to_dict(), allow_nan=False)
    safe = report.to_json_dict()
    text = json.dumps(safe, allow_nan=False)
    assert "Infinity" not in text and "NaN" not in text
    checks = {c["name"]: c for c in safe["checks"]}
    assert report.check("covariance.condition_number").value == math.inf
    assert checks["covariance.condition_number"]["value"] is None
    assert checks["regression.mean_observation_count"]["value"] is None
    assert checks["specific_risk.volatility"]["value"] == [None, None]
    assert safe["pass"] is False
    assert set(safe["failed"]) == {c.name for c in report.failed}
