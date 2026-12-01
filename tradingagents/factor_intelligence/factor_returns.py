"""Daily factor-return estimation (§9, Batch 2).

Each day, the universe's returns are regressed cross-sectionally on the fixed
exposure matrix by weighted least squares::

    r_t = X f_t + e_t,    f_t = (Xᵀ W X)⁻¹ Xᵀ W r_t

``estimate_factor_returns`` is pure numpy. Per day it reports the factor
returns, their standard errors and t-statistics, the observation count, the
weighted R², the condition number of XᵀWX, how many returns were clipped, and
the residual of every security in the regression.

- Weights are sqrt(market cap) by default (``weighting``).
- Each day's returns are clipped at ``clip_mads`` (5) median absolute
  deviations from that day's cross-sectional median before fitting. A day
  whose MAD is zero is not clipped.
- A name is in a day's regression when its return, every exposure and (for
  cap weights) a positive market cap are finite.
- A factor column with no non-zero exposure among that day's names is dropped
  for the day: its return, standard error and t-statistic are NaN (missing,
  not zero). SECTOR_OTHER has no universe names, so it never gets a return.
- A day with fewer than ``min_names`` (40) names is skipped and listed, as is
  a day whose remaining exposures are collinear or leave no residual degrees
  of freedom.
- Leverage is each name's diagonal of the day's WLS hat matrix
  H = X(XᵀWX)⁻¹XᵀW. Under the WLS variance assumption a residual's variance is
  (1 - h_ii) times the name's specific variance, which specific risk corrects.
- Residuals are each name's actual (unclipped) return minus its fitted
  return, so specific risk sees the jumps the clip keeps out of the factor
  estimates. R² and standard errors describe the fitted (clipped) regression.

There is no intercept: MARKET is a z-scored beta, and the sector dummies
(every universe name has exactly one) supply the level.

Exposures come from today's fundamentals (``build_universe_exposures``: Batch
1's ``build_security_exposures`` on the estimation universe only) and are held
fixed over the window; see ``FIXED_EXPOSURES_DISCLOSURE``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from tradingagents.factor_intelligence.catalog import active_model_version
from tradingagents.factor_intelligence.exposures import (
    ExposureStandardization,
    build_security_exposures,
    fit_exposure_standardization,
    standardize_security_exposures,
)
from tradingagents.factor_intelligence.fixtures import fixture_universe
from tradingagents.factor_intelligence.schemas import (
    FactorModelVersion,
    SecurityFactorExposure,
    SecurityFundamentalSnapshot,
)
from tradingagents.factor_intelligence.universe import ESTIMATION_UNIVERSE

WEIGHTINGS = ("sqrt_market_cap", "market_cap", "equal")
DEFAULT_WEIGHTING = "sqrt_market_cap"
DEFAULT_CLIP_MADS = 5.0
DEFAULT_MIN_NAMES = 40
# R² is NaN when the day's weighted total sum of squares is below this share
# of the weighted sum of squared returns (a flat cross-section).
_R2_RELATIVE_TOLERANCE = 1e-12

FIXED_EXPOSURES_DISCLOSURE = (
    "Factor exposures use today's fundamentals, held fixed over the whole "
    "estimation window, so past factor returns are estimated with information "
    "that was not available on those days. This departs from the "
    "no-future-information rule for factor-return estimation (§9)."
)


# --------------------------------------------------------------------------
# Exposures


@dataclass(frozen=True)
class UniverseExposures:
    """The estimation universe's fixed exposure matrix and market caps.

    ``standardization`` holds the universe's descriptor statistics, so a
    holding outside the universe is standardized against the universe alone
    (``holding_exposures``) and the model never depends on whose book asked.
    """

    symbols: tuple[str, ...]
    factor_codes: tuple[str, ...]
    matrix: np.ndarray  # symbols x factor_codes
    market_caps: np.ndarray  # one per symbol; NaN when unknown
    standardization: ExposureStandardization
    model: FactorModelVersion
    as_of: str

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.matrix, index=list(self.symbols), columns=list(self.factor_codes))


def _factor_codes(model: FactorModelVersion) -> tuple[str, ...]:
    return tuple(f.code for f in model.factor_definitions if f.id)


def _exposure_matrix(
    exposures: list[SecurityFactorExposure], symbols: Sequence[str], codes: Sequence[str]
) -> np.ndarray:
    col = {c: k for k, c in enumerate(codes)}
    row = {s: i for i, s in enumerate(symbols)}
    out = np.zeros((len(symbols), len(codes)))
    for exp in exposures:
        if exp.symbol in row and exp.factor_code in col:
            out[row[exp.symbol], col[exp.factor_code]] = float(exp.normalized_exposure)
    return out


def _market_cap(snapshot: SecurityFundamentalSnapshot) -> float:
    cap = snapshot.market_cap
    if cap is None or not math.isfinite(cap) or cap <= 0:
        return math.nan
    return float(cap)


def build_universe_exposures(
    snapshots: list[SecurityFundamentalSnapshot],
    *,
    model: FactorModelVersion,
    winsorize_pct: float = 0.025,
) -> UniverseExposures:
    """Exposures standardized over ``snapshots`` (the universe) and nothing else."""
    if not snapshots:
        raise ValueError("the estimation universe has no snapshots")
    symbols = tuple(s.symbol for s in snapshots)
    if len(set(symbols)) != len(symbols):
        raise ValueError("duplicate symbols in the estimation universe")
    codes = _factor_codes(model)
    exposures = build_security_exposures(snapshots, model=model, winsorize_pct=winsorize_pct)
    return UniverseExposures(
        symbols=symbols,
        factor_codes=codes,
        matrix=_exposure_matrix(exposures, symbols, codes),
        market_caps=np.array([_market_cap(s) for s in snapshots]),
        standardization=fit_exposure_standardization(
            snapshots, model=model, winsorize_pct=winsorize_pct
        ),
        model=model,
        as_of=snapshots[0].as_of,
    )


def fixture_universe_exposures(
    *,
    as_of: str,
    universe: Sequence[str] = ESTIMATION_UNIVERSE,
    model: FactorModelVersion | None = None,
) -> UniverseExposures:
    """Universe exposures from today's (fixture) fundamentals, held fixed."""
    symbols = [s.strip().upper() for s in universe]
    snapshots = fixture_universe(symbols, as_of=as_of)
    missing = sorted(set(symbols) - {s.symbol.upper() for s in snapshots})
    if missing:
        raise ValueError(f"no fixture fundamentals for universe names: {missing}")
    return build_universe_exposures(
        snapshots, model=model or active_model_version(as_of=as_of)
    )


def holding_exposures(
    snapshots: list[SecurityFundamentalSnapshot], universe: UniverseExposures
) -> pd.DataFrame:
    """Exposures (symbols x factor codes) of holdings, standardized with the
    universe's clip points, medians, means and standard deviations.

    Each holding is scored on its own, so neither the universe's exposures nor
    another holding's change with what is passed here. A universe name scores
    exactly as it does in ``universe.matrix``.
    """
    exposures = standardize_security_exposures(
        snapshots, model=universe.model, standardization=universe.standardization
    )
    symbols = list(dict.fromkeys(s.symbol for s in snapshots))
    return pd.DataFrame(
        _exposure_matrix(exposures, symbols, universe.factor_codes),
        index=symbols,
        columns=list(universe.factor_codes),
    )


# --------------------------------------------------------------------------
# Estimation


@dataclass(frozen=True)
class SkippedDay:
    index: int
    date: str | None
    observation_count: int
    reason: str


@dataclass(frozen=True)
class FactorReturnEstimate:
    """Per-day regression output. Arrays are indexed [day] or [day, column].

    NaN marks a missing value: a factor dropped that day, a skipped day, or a
    security outside that day's regression.
    """

    dates: tuple[str, ...] | None
    symbols: tuple[str, ...] | None
    factor_codes: tuple[str, ...] | None
    factor_returns: np.ndarray  # days x factors
    standard_errors: np.ndarray  # days x factors
    t_statistics: np.ndarray  # days x factors
    observation_count: np.ndarray  # days; names in the regression (or found, if skipped)
    r_squared: np.ndarray  # days; weighted, on the clipped returns
    condition_number: np.ndarray  # days; of XᵀWX over the day's active columns
    clipped_count: np.ndarray  # days; returns moved by the MAD clip
    residuals: np.ndarray  # days x securities; actual return - fitted
    leverage: np.ndarray  # days x securities; diagonal of the day's WLS hat matrix
    skipped_days: tuple[SkippedDay, ...]
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def estimated(self) -> np.ndarray:
        """True on the days that were estimated (not skipped)."""
        mask = np.ones(len(self.observation_count), dtype=bool)
        mask[[d.index for d in self.skipped_days]] = False
        return mask

    def _index(self) -> pd.Index:
        return pd.Index(self.dates if self.dates is not None else range(len(self.r_squared)))

    def factor_returns_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.factor_returns, index=self._index(), columns=self.factor_codes)

    def residuals_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.residuals, index=self._index(), columns=self.symbols)

    def leverage_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.leverage, index=self._index(), columns=self.symbols)

    def diagnostics_frame(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "observation_count": self.observation_count,
                "r_squared": self.r_squared,
                "condition_number": self.condition_number,
                "clipped_count": self.clipped_count,
            },
            index=self._index(),
        )


def regression_weights(market_caps: np.ndarray, weighting: str = DEFAULT_WEIGHTING) -> np.ndarray:
    """Raw (unnormalized) regression weight of each security; NaN when unusable."""
    caps = np.asarray(market_caps, dtype=float)
    if weighting == "equal":
        return np.ones_like(caps)
    usable = np.isfinite(caps) & (caps > 0)
    safe = np.where(usable, caps, np.nan)
    if weighting == "sqrt_market_cap":
        return np.sqrt(safe)
    if weighting == "market_cap":
        return safe
    raise ValueError(f"weighting must be one of {WEIGHTINGS}, got {weighting!r}")


def clip_to_mad(values: np.ndarray, clip_mads: float | None) -> tuple[np.ndarray, int]:
    """Clip at ``clip_mads`` raw MADs from the median; return the values and
    how many moved. No clip when ``clip_mads`` is None or the MAD is zero."""
    if clip_mads is None or values.size == 0:
        return values, 0
    med = float(np.median(values))
    mad = float(np.median(np.abs(values - med)))
    if not mad > 0:
        return values, 0
    lo, hi = med - clip_mads * mad, med + clip_mads * mad
    clipped = np.clip(values, lo, hi)
    return clipped, int(np.count_nonzero(clipped != values))


def _labels(values: Sequence | None, n: int, what: str) -> tuple[str, ...] | None:
    if values is None:
        return None
    out = tuple(str(v) for v in values)
    if len(out) != n:
        raise ValueError(f"{what} has {len(out)} labels for {n} entries")
    return out


def estimate_factor_returns(
    returns: np.ndarray,
    exposures: np.ndarray,
    market_caps: np.ndarray,
    *,
    weighting: str = DEFAULT_WEIGHTING,
    clip_mads: float | None = DEFAULT_CLIP_MADS,
    min_names: int = DEFAULT_MIN_NAMES,
    dates: Sequence | None = None,
    symbols: Sequence[str] | None = None,
    factor_codes: Sequence[str] | None = None,
) -> FactorReturnEstimate:
    """Daily cross-sectional WLS of ``returns`` (days x securities) on the
    fixed ``exposures`` (securities x factors), weighted by ``market_caps``.

    Labels (``dates``, ``symbols``, ``factor_codes``) are optional and only
    carried through to the result. Same inputs, same output.
    """
    R = np.asarray(returns, dtype=float)
    X = np.asarray(exposures, dtype=float)
    caps = np.asarray(market_caps, dtype=float)
    if R.ndim != 2 or X.ndim != 2 or caps.ndim != 1:
        raise ValueError("returns and exposures must be 2-D and market_caps 1-D")
    n_days, n_sec = R.shape
    if X.shape[0] != n_sec or caps.shape[0] != n_sec:
        raise ValueError(
            f"returns have {n_sec} securities, exposures {X.shape[0]}, market caps {caps.shape[0]}"
        )
    if weighting not in WEIGHTINGS:
        raise ValueError(f"weighting must be one of {WEIGHTINGS}, got {weighting!r}")
    if clip_mads is not None and not (math.isfinite(clip_mads) and clip_mads > 0):
        raise ValueError(f"clip_mads must be positive or None, got {clip_mads!r}")
    if isinstance(min_names, bool) or int(min_names) != min_names or min_names < 1:
        raise ValueError(f"min_names must be a positive integer, got {min_names!r}")
    n_fac = X.shape[1]
    date_labels = _labels(dates, n_days, "dates")

    weights = regression_weights(caps, weighting)
    static_ok = np.isfinite(weights) & np.isfinite(X).all(axis=1)

    f_out = np.full((n_days, n_fac), np.nan)
    se_out = np.full((n_days, n_fac), np.nan)
    t_out = np.full((n_days, n_fac), np.nan)
    obs_out = np.zeros(n_days, dtype=int)
    r2_out = np.full(n_days, np.nan)
    cond_out = np.full(n_days, np.nan)
    clip_out = np.zeros(n_days, dtype=int)
    resid_out = np.full((n_days, n_sec), np.nan)
    lev_out = np.full((n_days, n_sec), np.nan)
    skipped: list[SkippedDay] = []

    def skip(t: int, n: int, reason: str) -> None:
        skipped.append(
            SkippedDay(
                index=t,
                date=None if date_labels is None else date_labels[t],
                observation_count=n,
                reason=reason,
            )
        )

    for t in range(n_days):
        names = np.flatnonzero(static_ok & np.isfinite(R[t]))
        n = names.size
        obs_out[t] = n
        if n < min_names:
            skip(t, n, f"{n} names with returns, fewer than the minimum {min_names}")
            continue

        Xd = X[names]
        cols = np.flatnonzero((Xd != 0).any(axis=0))
        k = cols.size
        if k == 0:
            skip(t, n, "no factor has a non-zero exposure")
            continue
        if n <= k:
            skip(t, n, f"{n} names leave no residual degrees of freedom for {k} factors")
            continue
        Xa = Xd[:, cols]
        r_raw = R[t, names]
        r_fit, clip_out[t] = clip_to_mad(r_raw, clip_mads)
        w = weights[names] / weights[names].mean()
        sw = np.sqrt(w)

        # SVD of the weighted design: XᵀWX = V S² Vᵀ.
        U, s, Vt = np.linalg.svd(sw[:, None] * Xa, full_matrices=False)
        tol = s[0] * max(n, k) * np.finfo(float).eps
        if s[-1] <= tol:
            skip(t, n, "the day's exposures are collinear (XᵀWX is singular)")
            continue
        f = Vt.T @ ((U.T @ (sw * r_fit)) / s)
        xtwx_inv_diag = ((Vt.T / s) ** 2).sum(axis=1)

        fitted = Xa @ f
        e_fit = r_fit - fitted
        sigma2 = float(np.sum(w * e_fit**2) / (n - k))
        se = np.sqrt(sigma2 * xtwx_inv_diag)
        mean_w = float(np.sum(w * r_fit) / np.sum(w))
        total = float(np.sum(w * (r_fit - mean_w) ** 2))

        f_out[t, cols] = f
        se_out[t, cols] = se
        with np.errstate(divide="ignore", invalid="ignore"):
            t_out[t, cols] = f / se
        # On a flat day (every name the same return) the total sum of squares
        # is float noise, not zero: R² is undefined there, so NaN.
        r2_out[t] = (
            1.0 - float(np.sum(w * e_fit**2)) / total
            if total > _R2_RELATIVE_TOLERANCE * float(np.sum(w * r_fit**2))
            else np.nan
        )
        cond_out[t] = float((s[0] / s[-1]) ** 2)
        resid_out[t, names] = r_raw - fitted
        # h_ii = w_i x_i'(X'WX)^-1 x_i: the share of a name's own return its
        # fit absorbs. Specific risk divides squared residuals by 1 - h_ii.
        lev_out[t, names] = (U**2).sum(axis=1)

    return FactorReturnEstimate(
        dates=date_labels,
        symbols=_labels(symbols, n_sec, "symbols"),
        factor_codes=_labels(factor_codes, n_fac, "factor_codes"),
        factor_returns=f_out,
        standard_errors=se_out,
        t_statistics=t_out,
        observation_count=obs_out,
        r_squared=r2_out,
        condition_number=cond_out,
        clipped_count=clip_out,
        residuals=resid_out,
        leverage=lev_out,
        skipped_days=tuple(skipped),
        parameters=estimation_parameters(
            weighting=weighting, clip_mads=clip_mads, min_names=min_names
        ),
    )


def estimation_parameters(
    *,
    weighting: str = DEFAULT_WEIGHTING,
    clip_mads: float | None = DEFAULT_CLIP_MADS,
    min_names: int = DEFAULT_MIN_NAMES,
) -> dict[str, Any]:
    """The §9 parameters as recorded on a model version."""
    return {
        "regression": "cross_sectional_wls",
        "regression_weights": weighting,
        "return_clip_mads": clip_mads,
        "min_names_per_day": int(min_names),
        "intercept": "none (sector dummies; MARKET is z-scored beta)",
        "residuals": "actual return minus fitted (unclipped)",
        "exposures": "today's fundamentals held fixed over the window",
    }


def estimate_universe_factor_returns(
    returns: pd.DataFrame,
    universe: UniverseExposures,
    *,
    weighting: str = DEFAULT_WEIGHTING,
    clip_mads: float | None = DEFAULT_CLIP_MADS,
    min_names: int = DEFAULT_MIN_NAMES,
) -> FactorReturnEstimate:
    """Run ``estimate_factor_returns`` on a dates x symbols returns frame (e.g.
    ``PriceHistory.returns``), using the universe's columns. A universe name
    missing from the frame has no returns."""
    frame = returns.reindex(columns=list(universe.symbols))
    index = frame.index
    if isinstance(index, pd.DatetimeIndex):
        dates = [d.strftime("%Y-%m-%d") for d in index]
    else:
        dates = [str(d) for d in index]
    return estimate_factor_returns(
        frame.to_numpy(dtype=float),
        universe.matrix,
        universe.market_caps,
        weighting=weighting,
        clip_mads=clip_mads,
        min_names=min_names,
        dates=dates,
        symbols=universe.symbols,
        factor_codes=universe.factor_codes,
    )
