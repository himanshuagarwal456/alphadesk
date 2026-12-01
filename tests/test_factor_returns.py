"""Batch 2 risk model: daily WLS factor-return estimation (§9).

Fixture prices only; no test here touches the network.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices
from tradingagents.factor_intelligence.catalog import active_model_version
from tradingagents.factor_intelligence.characteristics import (
    impute_with_median,
    standardize,
    winsorize,
)
from tradingagents.factor_intelligence.exposures import (
    build_security_exposures,
    fit_exposure_standardization,
)
from tradingagents.factor_intelligence.factor_returns import (
    DEFAULT_CLIP_MADS,
    DEFAULT_MIN_NAMES,
    DEFAULT_WEIGHTING,
    FIXED_EXPOSURES_DISCLOSURE,
    build_universe_exposures,
    clip_to_mad,
    estimate_factor_returns,
    estimate_universe_factor_returns,
    fixture_universe_exposures,
    holding_exposures,
)
from tradingagents.factor_intelligence.fixtures import (
    fixture_snapshot,
    fixture_universe,
    synthetic_snapshot_from_position,
)
from tradingagents.factor_intelligence.universe import (
    ESTIMATED_SECTOR_CODES,
    ESTIMATION_UNIVERSE,
    UNIVERSE_BY_SECTOR,
)

AS_OF = "2026-11-27"
UNIVERSE = list(ESTIMATION_UNIVERSE)
STYLE = list(prices.STYLE_FACTOR_CODES)  # MARKET plus the eight style factors
PLANTED = list(prices.PLANTED_FACTOR_CODES)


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


def _corr(a, b) -> float:
    return float(np.corrcoef(np.asarray(a, float), np.asarray(b, float))[0, 1])


def _unneutralized_model():
    """The Batch 1 model without its neutralizations (raw LIQUIDITY, as in 1.0.0)."""
    model = active_model_version(as_of=AS_OF)
    params = {**model.estimation_parameters, "neutralize": {}}
    return model.model_copy(update={"estimation_parameters": params})


@pytest.fixture(scope="module")
def raw_universe():
    return build_universe_exposures(
        fixture_universe(UNIVERSE, as_of=AS_OF), model=_unneutralized_model()
    )


# --------------------------------------------------------------------------
# Exposures


def test_universe_exposures_are_batch1_exposures_of_the_universe_alone(universe) -> None:
    model = active_model_version(as_of=AS_OF)
    snaps = fixture_universe(UNIVERSE, as_of=AS_OF)
    expected = {
        (e.symbol, e.factor_code): e.normalized_exposure
        for e in build_security_exposures(snaps, model=model)
    }
    frame = universe.frame()
    assert list(frame.index) == UNIVERSE
    assert len(expected) == frame.size
    for (symbol, code), value in expected.items():
        assert frame.loc[symbol, code] == value
    # The fixture prices were planted on these very exposures.
    planted_exposures = prices.fixture_exposures(UNIVERSE)
    assert np.array_equal(frame[list(planted_exposures.columns)].to_numpy(), planted_exposures.to_numpy())
    assert np.array_equal(universe.market_caps, [s.market_cap for s in snaps])


def test_market_is_z_scored_beta_and_sector_dummies_supply_the_intercept(universe) -> None:
    frame = universe.frame()
    betas = [fixture_snapshot(s, as_of=AS_OF).beta for s in UNIVERSE]
    expected = standardize(impute_with_median(winsorize(betas, pct=0.025)))
    assert np.allclose(frame["MARKET"], expected, rtol=0, atol=1e-12)
    assert abs(frame["MARKET"].mean()) < 1e-12
    assert frame["MARKET"].std(ddof=0) == pytest.approx(1.0)
    # No intercept column; every name has exactly one estimated sector dummy.
    sectors = frame[list(ESTIMATED_SECTOR_CODES)]
    assert set(np.unique(sectors.to_numpy())) == {0.0, 1.0}
    assert (sectors.sum(axis=1) == 1.0).all()
    assert (frame["SECTOR_OTHER"] == 0.0).all()
    for code, names in UNIVERSE_BY_SECTOR.items():
        assert sorted(frame.index[frame[code] == 1.0]) == sorted(names)


def test_holding_is_standardized_with_the_universe_statistics(universe) -> None:
    newipo = fixture_snapshot("NEWIPO", as_of=AS_OF)
    unknown = synthetic_snapshot_from_position("ZZZT", as_of=AS_OF, market_value=2e5)
    aapl = fixture_snapshot("AAPL", as_of=AS_OF)

    both = holding_exposures([newipo, unknown], universe)
    alone = holding_exposures([newipo], universe)
    # A holding's exposures don't depend on the other holdings asked about.
    assert np.array_equal(both.loc["NEWIPO"].to_numpy(), alone.loc["NEWIPO"].to_numpy())
    # A universe name scores exactly as it does in the universe matrix.
    assert np.array_equal(
        holding_exposures([aapl], universe).loc["AAPL"].to_numpy(),
        universe.frame().loc["AAPL"].to_numpy(),
    )
    # The universe's own exposures are untouched by holdings.
    assert np.array_equal(fixture_universe_exposures(as_of=AS_OF).matrix, universe.matrix)

    # MARKET = (beta - universe mean) / universe std, beta clipped to the universe's range.
    betas = [fixture_snapshot(s, as_of=AS_OF).beta for s in UNIVERSE]
    clipped = winsorize(betas, pct=0.025)
    filled = impute_with_median(clipped)
    mean = sum(filled) / len(filled)
    std = math.sqrt(sum((b - mean) ** 2 for b in filled) / len(filled))
    lo, hi = min(clipped), max(clipped)
    assert both.loc["ZZZT", "MARKET"] == pytest.approx((min(max(1.0, lo), hi) - mean) / std)
    assert both.loc["NEWIPO", "MARKET"] == pytest.approx((min(max(1.80, lo), hi) - mean) / std)
    # An unknown sector lands in SECTOR_OTHER, which the universe never estimates.
    assert both.loc["ZZZT", "SECTOR_OTHER"] == 1.0
    assert both.loc["NEWIPO", "SECTOR_TECHNOLOGY"] == 1.0
    # Standardizing NEWIPO inside a universe+NEWIPO cross-section (Batch 1 style)
    # would move it: the helper's answer is the universe-only one.
    pooled = build_security_exposures(
        [*fixture_universe(UNIVERSE, as_of=AS_OF), newipo], model=universe.model
    )
    pooled_market = next(
        e.normalized_exposure for e in pooled if e.symbol == "NEWIPO" and e.factor_code == "MARKET"
    )
    assert pooled_market != pytest.approx(both.loc["NEWIPO", "MARKET"])


def test_liquidity_is_the_rezscored_residual_of_an_ols_on_size(universe, raw_universe) -> None:
    frame, raw = universe.frame(), raw_universe.frame()
    # Without neutralization LIQUIDITY and SIZE are nearly collinear on the
    # universe; with it they are uncorrelated.
    assert _corr(raw["SIZE"], raw["LIQUIDITY"]) < -0.9
    assert abs(_corr(frame["SIZE"], frame["LIQUIDITY"])) <= 0.05
    # Only LIQUIDITY moves.
    others = [c for c in frame.columns if c != "LIQUIDITY"]
    assert np.array_equal(frame[others].to_numpy(), raw[others].to_numpy())

    # The fit: an equal-weighted OLS with intercept of the LIQUIDITY score on
    # the SIZE score over the universe, and the residual's moments.
    (fit,) = universe.standardization.neutralizations
    assert (fit.factor, fit.against, fit.names, fit.applied) == ("LIQUIDITY", "SIZE", 50, True)
    assert fit.skipped_reason is None
    slope, intercept = np.polyfit(raw["SIZE"], raw["LIQUIDITY"], 1)
    assert fit.slope == pytest.approx(slope, rel=1e-9)
    assert fit.intercept == pytest.approx(intercept, abs=1e-12)
    resid = raw["LIQUIDITY"] - intercept - slope * raw["SIZE"]
    assert fit.residual_moments == pytest.approx((resid.mean(), resid.std(ddof=0)), abs=1e-12)
    expected = (resid - resid.mean()) / resid.std(ddof=0)
    assert np.allclose(frame["LIQUIDITY"], expected, rtol=0, atol=1e-12)
    assert abs(frame["LIQUIDITY"].mean()) < 1e-12
    assert frame["LIQUIDITY"].std(ddof=0) == pytest.approx(1.0)


def test_a_holding_is_neutralized_with_the_universe_fit(universe, raw_universe) -> None:
    newipo = fixture_snapshot("NEWIPO", as_of=AS_OF)
    unknown = synthetic_snapshot_from_position("ZZZT", as_of=AS_OF, market_value=2e5)
    both = holding_exposures([newipo, unknown], universe)
    alone = holding_exposures([newipo], universe)
    assert both.loc["NEWIPO", "LIQUIDITY"] == alone.loc["NEWIPO", "LIQUIDITY"]

    # Scored with the universe's descriptor statistics, then the universe's
    # slope, intercept and residual moments.
    (fit,) = universe.standardization.neutralizations
    mean, std = fit.residual_moments
    raw = holding_exposures([newipo, unknown], raw_universe)
    for symbol in ("NEWIPO", "ZZZT"):
        resid = raw.loc[symbol, "LIQUIDITY"] - fit.intercept - fit.slope * raw.loc[symbol, "SIZE"]
        assert both.loc[symbol, "LIQUIDITY"] == pytest.approx((resid - mean) / std, abs=1e-12)
        assert both.loc[symbol, "SIZE"] == raw.loc[symbol, "SIZE"]

    # Adding holdings moves no one else's exposures: the universe's are
    # rebuilt unchanged, and a universe name scores as in the matrix.
    assert np.array_equal(fixture_universe_exposures(as_of=AS_OF).matrix, universe.matrix)
    assert holding_exposures([fixture_snapshot("AAPL", as_of=AS_OF)], universe).loc[
        "AAPL", "LIQUIDITY"
    ] == universe.frame().loc["AAPL", "LIQUIDITY"]
    # Refitting with the holdings in the cross-section would give another fit.
    pooled = fit_exposure_standardization(
        [*fixture_universe(UNIVERSE, as_of=AS_OF), newipo, unknown], model=universe.model
    )
    assert pooled.neutralizations[0].slope != pytest.approx(fit.slope)


# --------------------------------------------------------------------------
# Recovery on fixture prices


def test_low_noise_fixture_prices_recover_every_planted_factor(universe) -> None:
    """The planted model at 1/10 of its specific noise, without the MAD clip.

    At full noise the 50 names separate MARKET from LOW_VOLATILITY poorly
    (their exposures correlate at about -0.93), for any estimator; with less
    noise every planted factor comes back. The clip is
    off because on low-noise days the MAD is small enough for a 5-MAD clip to
    cut factor-driven returns; it is tested at full noise below.
    """
    low = prices.synthetic_returns(UNIVERSE, as_of=AS_OF, specific_scale=0.1)
    est = estimate_universe_factor_returns(low.returns, universe, clip_mads=None)
    estimated = est.factor_returns_frame()
    assert est.skipped_days == ()
    corrs = {c: _corr(estimated[c], low.factor_returns[c]) for c in PLANTED}
    for code in STYLE:
        assert corrs[code] > 0.9, (code, corrs[code])
    for code in ESTIMATED_SECTOR_CODES:
        assert corrs[code] > 0.95, (code, corrs[code])


def test_full_noise_estimates_are_unbiased_with_default_parameters(planted, estimate) -> None:
    estimated = estimate.factor_returns_frame()
    n_days = len(estimated)
    assert estimate.skipped_days == ()
    assert estimate.parameters["regression_weights"] == "sqrt_market_cap"
    for code in PLANTED:
        truth = planted.factor_returns[code].to_numpy()
        est = estimated[code].to_numpy()
        err = est - truth
        # Regressing the estimate on the truth gives a slope of 1, within the
        # sampling error the estimation noise allows over the window.
        slope = np.cov(truth, est)[0, 1] / truth.var(ddof=1)
        slope_tol = 4 * err.std() / truth.std() / math.sqrt(n_days)
        assert abs(slope - 1.0) < slope_tol, (code, slope, slope_tol)
        # And the errors average out to zero.
        assert abs(err.mean()) < 4 * err.std() / math.sqrt(n_days), code
    # Well-identified factors are recovered even at full noise.
    for code in ("MOMENTUM", "GROWTH", *ESTIMATED_SECTOR_CODES):
        assert _corr(estimated[code], planted.factor_returns[code]) > 0.8, code


def test_size_and_liquidity_returns_are_told_apart_on_fixture_prices(planted, estimate) -> None:
    # With LIQUIDITY neutralized against SIZE the regression no longer splits
    # one size move between the two: their estimated returns correlated 0.79
    # before, and recovery was 0.44 (SIZE) and 0.32 (LIQUIDITY).
    estimated = estimate.factor_returns_frame()
    assert abs(_corr(estimated["SIZE"], estimated["LIQUIDITY"])) < 0.5
    assert _corr(estimated["SIZE"], planted.factor_returns["SIZE"]) > 0.75
    assert _corr(estimated["LIQUIDITY"], planted.factor_returns["LIQUIDITY"]) > 0.6


def test_a_live_sized_pair_reads_collinear_on_raw_exposures_and_not_on_neutralized_ones(
    universe, raw_universe
) -> None:
    # Planted SIZE/LIQUIDITY returns correlated 0.9 at about 21%/24% a year,
    # on raw exposures. Regressing on raw exposures shows the pair as planted
    # (live prices showed this); on the model's neutralized exposures, the
    # LIQUIDITY factor is the small part size doesn't explain.
    pair = prices.CorrelatedSizeLiquidity()
    synth = prices.synthetic_returns(UNIVERSE, as_of=AS_OF, size_liquidity=pair)
    raw = estimate_universe_factor_returns(synth.returns, raw_universe).factor_returns_frame()
    assert _corr(raw["SIZE"], raw["LIQUIDITY"]) > 0.85
    vols = raw[["SIZE", "LIQUIDITY"]].std() * math.sqrt(252)
    assert vols.to_numpy() == pytest.approx([0.21, 0.24], rel=0.15)

    neutral = estimate_universe_factor_returns(synth.returns, universe).factor_returns_frame()
    assert abs(_corr(neutral["SIZE"], neutral["LIQUIDITY"])) < 0.5
    assert neutral["LIQUIDITY"].std() < 0.5 * raw["LIQUIDITY"].std()


def test_full_noise_diagnostics_and_residuals(universe, planted, estimate) -> None:
    n_days = len(planted.returns)
    assert estimate.factor_returns.shape == (n_days, len(universe.factor_codes))
    assert estimate.residuals.shape == (n_days, len(UNIVERSE))
    assert (estimate.observation_count == len(UNIVERSE)).all()
    assert np.isfinite(estimate.r_squared).all()
    assert np.median(estimate.r_squared) > 0.8
    assert ((estimate.r_squared > 0) & (estimate.r_squared <= 1)).all()
    # Fixed exposures and caps: XᵀWX, and its condition number, are the same every day.
    assert np.ptp(estimate.condition_number) < 1e-6 * estimate.condition_number[0]
    assert 1 < estimate.condition_number[0] < 1e4
    assert estimate.dates[-1] == AS_OF
    assert estimate.symbols == tuple(UNIVERSE)
    # Residuals track the planted specific returns.
    resid = estimate.residuals_frame()
    for symbol in ("AAPL", "XOM", "O"):
        assert _corr(resid[symbol], planted.specific_returns[symbol]) > 0.6, symbol
    # Diagnostics frame lines up with the dates.
    diag = estimate.diagnostics_frame()
    assert list(diag.columns) == ["observation_count", "r_squared", "condition_number", "clipped_count"]
    assert list(diag.index) == list(estimate.dates)


def test_sector_other_has_no_universe_names_and_so_no_return(universe, estimate) -> None:
    k = universe.factor_codes.index("SECTOR_OTHER")
    assert np.isnan(estimate.factor_returns[:, k]).all()
    assert np.isnan(estimate.standard_errors[:, k]).all()
    assert np.isnan(estimate.t_statistics[:, k]).all()
    estimated = [c for c in universe.factor_codes if c != "SECTOR_OTHER"]
    assert estimate.factor_returns_frame()[estimated].notna().all().all()


def test_standard_errors_are_right_when_noise_follows_the_regression_weights(universe) -> None:
    """Specific variance ∝ 1/sqrt(cap) is the WLS assumption; under it the
    reported standard errors match the actual estimation error."""
    rng = np.random.default_rng(7)
    n_days = 2000
    codes = [c for c in universe.factor_codes if c != "SECTOR_OTHER"]
    cols = [universe.factor_codes.index(c) for c in codes]
    truth = rng.normal(0.0, 0.005, (n_days, len(codes)))
    w = np.sqrt(universe.market_caps)
    noise_vol = 0.01 * np.sqrt(w.mean() / w)
    returns = truth @ universe.matrix[:, cols].T + rng.standard_normal((n_days, len(UNIVERSE))) * noise_vol
    est = estimate_factor_returns(returns, universe.matrix, universe.market_caps, clip_mads=None)
    z = (est.factor_returns[:, cols] - truth) / est.standard_errors[:, cols]
    assert np.allclose(z.std(axis=0), 1.0, atol=0.08), dict(zip(codes, z.std(axis=0).round(3), strict=True))
    assert np.allclose(est.t_statistics[:, cols], est.factor_returns[:, cols] / est.standard_errors[:, cols])


def test_estimation_is_deterministic(universe) -> None:
    history_a = prices.load_price_history(as_of=AS_OF)
    history_b = prices.load_price_history(as_of=AS_OF)
    a = estimate_universe_factor_returns(history_a.returns, universe)
    b = estimate_universe_factor_returns(
        history_b.returns, fixture_universe_exposures(as_of=AS_OF)
    )
    assert history_a.price_source == "fixture"
    for name in (
        "factor_returns",
        "standard_errors",
        "t_statistics",
        "observation_count",
        "r_squared",
        "condition_number",
        "clipped_count",
        "residuals",
    ):
        assert np.array_equal(getattr(a, name), getattr(b, name), equal_nan=True), name
    assert a.skipped_days == b.skipped_days
    assert a.dates == b.dates
    assert a.parameters == b.parameters


# --------------------------------------------------------------------------
# The daily rules


def test_weights_are_sqrt_market_cap(universe, planted) -> None:
    day = planted.returns.iloc[-1][UNIVERSE].to_numpy()
    X = universe.matrix
    active = (X != 0).any(axis=0)
    est = estimate_factor_returns(day[None, :], X, universe.market_caps, clip_mads=None)
    sw = np.sqrt(np.sqrt(universe.market_caps))
    expected, *_ = np.linalg.lstsq(sw[:, None] * X[:, active], sw * day, rcond=None)
    assert np.allclose(est.factor_returns[0, active], expected, rtol=0, atol=1e-12)

    w = np.sqrt(universe.market_caps)
    xtwx = X[:, active].T @ (w[:, None] * X[:, active])
    assert est.condition_number[0] == pytest.approx(np.linalg.cond(xtwx), rel=1e-6)
    resid = day - X[:, active] @ expected
    mean_w = np.sum(w * day) / w.sum()
    r2 = 1 - np.sum(w * resid**2) / np.sum(w * (day - mean_w) ** 2)
    assert est.r_squared[0] == pytest.approx(r2, abs=1e-10)
    assert np.allclose(est.residuals[0], resid, atol=1e-12)

    equal = estimate_factor_returns(
        day[None, :], X, universe.market_caps, weighting="equal", clip_mads=None
    )
    assert not np.allclose(equal.factor_returns[0, active], expected)


def test_returns_are_clipped_at_five_mads_and_residuals_keep_the_outlier(universe, planted) -> None:
    clean = planted.returns[UNIVERSE].iloc[-5:].to_numpy().copy()
    shocked = clean.copy()
    j = UNIVERSE.index("NVDA")
    shocked[2, j] = 3.0  # a +300% day: a bad print or a real jump

    est_clean = estimate_factor_returns(clean, universe.matrix, universe.market_caps)
    est_clip = estimate_factor_returns(shocked, universe.matrix, universe.market_caps)
    est_raw = estimate_factor_returns(shocked, universe.matrix, universe.market_caps, clip_mads=None)
    active = np.isfinite(est_clean.factor_returns[2])

    move_clip = np.abs(est_clip.factor_returns[2, active] - est_clean.factor_returns[2, active]).max()
    move_raw = np.abs(est_raw.factor_returns[2, active] - est_clean.factor_returns[2, active]).max()
    assert move_raw > 0.3  # unclipped, one name drags whole factors around
    assert move_clip < move_raw / 10
    # The fit is exactly the regression on the day's returns clipped to median ± 5 MAD.
    row = shocked[2]
    med = np.median(row)
    mad = np.median(np.abs(row - med))
    by_hand = estimate_factor_returns(
        np.clip(row, med - 5 * mad, med + 5 * mad)[None, :],
        universe.matrix,
        universe.market_caps,
        clip_mads=None,
    )
    assert np.allclose(est_clip.factor_returns[2], by_hand.factor_returns[0], equal_nan=True, atol=1e-15)
    assert est_clip.clipped_count[2] >= 1
    # Other days are untouched.
    others = [0, 1, 3, 4]
    assert np.array_equal(est_clip.factor_returns[others], est_clean.factor_returns[others], equal_nan=True)
    # Residuals are against the actual return, outlier included.
    fitted = shocked[2, j] - est_clip.residuals[2, j]
    assert est_clip.residuals[2, j] > 2.5
    assert abs(fitted) < 0.2


def test_clip_to_mad_bounds() -> None:
    values = np.array([0.0, 0.01, -0.01, 0.02, -0.02, 1.0, -1.0])
    med, mad = 0.0, 0.02  # |deviations|: 0, .01, .01, .02, .02, 1, 1
    clipped, moved = clip_to_mad(values, 5.0)
    assert moved == 2
    assert clipped.max() == pytest.approx(med + 5 * mad)
    assert clipped.min() == pytest.approx(med - 5 * mad)
    assert np.array_equal(clipped[:5], values[:5])
    # Zero MAD: nothing to scale by, nothing is clipped.
    flat = np.array([0.0, 0.0, 0.0, 0.0, 0.5])
    assert np.array_equal(clip_to_mad(flat, 5.0)[0], flat)
    assert clip_to_mad(values, None)[1] == 0


def test_day_with_fewer_than_40_names_is_skipped_and_listed(universe, planted) -> None:
    frame = planted.returns[UNIVERSE].iloc[-4:].copy()
    # Day 1 keeps 40 names (one dropped per sector): estimated.
    frame.iloc[1, [UNIVERSE.index(names[0]) for names in UNIVERSE_BY_SECTOR.values()]] = np.nan
    # Day 2 keeps 39: skipped.
    frame.iloc[2, list(range(11))] = np.nan
    est = estimate_universe_factor_returns(frame, universe)

    assert est.observation_count.tolist() == [50, 40, 39, 50]
    assert len(est.skipped_days) == 1
    skipped = est.skipped_days[0]
    assert skipped.index == 2
    assert skipped.date == frame.index[2].strftime("%Y-%m-%d")
    assert skipped.observation_count == 39
    assert "39" in skipped.reason and "40" in skipped.reason
    assert est.estimated.tolist() == [True, True, False, True]
    assert np.isnan(est.factor_returns[2]).all()
    assert np.isnan(est.residuals[2]).all()
    assert math.isnan(est.r_squared[2]) and math.isnan(est.condition_number[2])
    assert np.isfinite(est.r_squared[[0, 1, 3]]).all()
    # A missing return means no residual for that name that day.
    assert np.isnan(est.residuals[1, UNIVERSE.index("AAPL")])
    assert np.isfinite(est.residuals[1, UNIVERSE.index("MSFT")])

    # The minimum is an argument.
    est_35 = estimate_universe_factor_returns(frame, universe, min_names=35)
    assert est_35.skipped_days == ()
    assert est_35.parameters["min_names_per_day"] == 35


def test_factor_with_no_names_that_day_is_dropped_as_missing_not_zero(universe, planted) -> None:
    frame = planted.returns[UNIVERSE].iloc[-3:].copy()
    energy = list(UNIVERSE_BY_SECTOR["SECTOR_ENERGY"])
    frame.loc[frame.index[1], energy] = np.nan  # no energy name trades on day 1
    est = estimate_universe_factor_returns(frame, universe)
    returns = est.factor_returns_frame()
    ses = pd.DataFrame(est.standard_errors, columns=list(universe.factor_codes))

    assert est.skipped_days == ()
    assert est.observation_count[1] == 45
    assert math.isnan(returns["SECTOR_ENERGY"].iloc[1])
    assert math.isnan(ses["SECTOR_ENERGY"].iloc[1])
    assert returns["SECTOR_ENERGY"].iloc[[0, 2]].notna().all()
    others = [c for c in universe.factor_codes if c not in ("SECTOR_ENERGY", "SECTOR_OTHER")]
    assert returns[others].iloc[1].notna().all()
    assert np.isnan(est.residuals[1, [UNIVERSE.index(s) for s in energy]]).all()


def test_collinear_day_is_skipped_not_solved() -> None:
    rng = np.random.default_rng(3)
    n = 45
    X = np.column_stack([np.ones(n), rng.standard_normal(n)])
    X = np.column_stack([X, 2 * X[:, 1]])  # third factor duplicates the second
    returns = rng.normal(0, 0.01, (2, n))
    est = estimate_factor_returns(returns, X, np.full(n, 1e11))
    assert [d.index for d in est.skipped_days] == [0, 1]
    assert all("collinear" in d.reason for d in est.skipped_days)
    assert np.isnan(est.factor_returns).all()


def test_name_without_a_market_cap_stays_out_of_the_regression(universe, planted) -> None:
    caps = universe.market_caps.copy()
    caps[UNIVERSE.index("AAPL")] = np.nan
    day = planted.returns[UNIVERSE].iloc[-2:].to_numpy()
    est = estimate_factor_returns(day, universe.matrix, caps)
    assert (est.observation_count == 49).all()
    assert np.isnan(est.residuals[:, UNIVERSE.index("AAPL")]).all()
    # Equal weights don't need caps.
    eq = estimate_factor_returns(day, universe.matrix, caps, weighting="equal")
    assert (eq.observation_count == 50).all()


def test_parameters_default_and_are_recorded(estimate) -> None:
    assert (DEFAULT_WEIGHTING, DEFAULT_CLIP_MADS, DEFAULT_MIN_NAMES) == ("sqrt_market_cap", 5.0, 40)
    params = estimate.parameters
    assert params["regression_weights"] == "sqrt_market_cap"
    assert params["return_clip_mads"] == 5.0
    assert params["min_names_per_day"] == 40
    assert "fixed" in params["exposures"]
    assert "no-future-information" in FIXED_EXPOSURES_DISCLOSURE


def test_bad_inputs_are_refused(universe) -> None:
    R = np.zeros((3, len(UNIVERSE)))
    with pytest.raises(ValueError):
        estimate_factor_returns(R[:, :-1], universe.matrix, universe.market_caps)
    with pytest.raises(ValueError):
        estimate_factor_returns(R, universe.matrix, universe.market_caps[:-1])
    with pytest.raises(ValueError):
        estimate_factor_returns(R, universe.matrix, universe.market_caps, weighting="cap")
    with pytest.raises(ValueError):
        estimate_factor_returns(R, universe.matrix, universe.market_caps, clip_mads=0)
    with pytest.raises(ValueError):
        estimate_factor_returns(R, universe.matrix, universe.market_caps, min_names=0)
    with pytest.raises(ValueError, match="min_names"):
        estimate_factor_returns(R, universe.matrix, universe.market_caps, min_names=True)
    with pytest.raises(ValueError):
        estimate_factor_returns(R, universe.matrix, universe.market_caps, dates=["2026-01-01"])
    with pytest.raises(ValueError, match="no fixture fundamentals"):
        fixture_universe_exposures(as_of=AS_OF, universe=[*UNIVERSE, "NOPE"])


# --------------------------------------------------------------------------
# The fixture's noise scale


def test_specific_scale_only_scales_the_specific_noise(planted) -> None:
    same = prices.synthetic_returns(UNIVERSE, as_of=AS_OF, specific_scale=1.0)
    assert np.array_equal(same.returns.to_numpy(), planted.returns.to_numpy())
    low = prices.synthetic_returns(UNIVERSE, as_of=AS_OF, specific_scale=0.1)
    assert np.array_equal(low.factor_returns.to_numpy(), planted.factor_returns.to_numpy())
    assert np.allclose(low.specific_returns, 0.1 * planted.specific_returns, rtol=1e-12, atol=0)
    assert np.allclose(low.specific_vols, 0.1 * planted.specific_vols)
    with pytest.raises(ValueError):
        prices.synthetic_returns(UNIVERSE, as_of=AS_OF, specific_scale=-1.0)


def test_r_squared_is_nan_on_a_flat_day(universe) -> None:
    # Every name has the same return: the total sum of squares is float noise,
    # so R² is undefined (it used to come out as about -235).
    flat = estimate_factor_returns(
        np.full((1, len(universe.symbols)), 0.01), universe.matrix, universe.market_caps
    )
    assert flat.skipped_days == ()
    assert math.isnan(flat.r_squared[0])
    zero = estimate_factor_returns(
        np.zeros((1, len(universe.symbols))), universe.matrix, universe.market_caps
    )
    assert math.isnan(zero.r_squared[0])
    # An ordinary day still gets a real R².
    rng = np.random.default_rng(11)
    day = estimate_factor_returns(
        rng.normal(0, 0.01, (1, len(universe.symbols))), universe.matrix, universe.market_caps
    )
    assert 0.0 <= day.r_squared[0] <= 1.0
