"""Factor covariance (§10, Batch 2).

``estimate_factor_covariance`` turns the daily factor returns of §9
(``FactorReturnEstimate.factor_returns``) into an annualized covariance
matrix. Pure numpy.

- Exponentially weighted: a day ``a`` trading days before the window's last
  day has weight 0.5 ** (a / half_life); half-life 90 days by default.
- Demeaned with the weighted mean, and divided by the reliability-weights
  denominator Σw - Σw²/Σw, so equal weights give the usual sample covariance.
- Shrunk toward the equal-weighted covariance of the same days with
  intensity ``shrinkage`` (0.1): C = (1 - δ) S_ewma + δ S_equal, where
  S_equal is the plain sample covariance of the days used (demeaned with
  their simple mean, divided by n - 1). The target is stable (every day of
  the window weighs the same) and keeps the correlation structure, so a book
  hedged across correlated factors (SIZE against LIQUIDITY, one sector
  against another) keeps its hedge. Shrinking toward the matrix's own
  diagonal instead cut every correlation by δ, which read such books 20-40%
  high on live prices. ``sample_matrix`` is the EWMA matrix before shrinkage.
- Annualized ×252.

A factor with no return on any day of the window (SECTOR_OTHER, which has no
universe names) is left out and listed in ``excluded_factors``. The matrix is
estimated on the days where every remaining factor has a return: skipped
days, and the rare day a factor was dropped, are left out whole, which keeps
the matrix positive semidefinite. Every day left out is listed in
``dropped_days`` with its reason, including a day with a non-finite (inf)
factor return.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_COVARIANCE_HALF_LIFE = 90.0
DEFAULT_SHRINKAGE = 0.1
SHRINKAGE_TARGET = "equal-weighted window covariance"
ANNUALIZATION = 252


def ewma_weights(n: int, half_life: float) -> np.ndarray:
    """Weights of ``n`` days, oldest first; the last day weighs 1."""
    if not (math.isfinite(half_life) and half_life > 0):
        raise ValueError(f"half_life must be positive, got {half_life!r}")
    age = np.arange(n - 1, -1, -1, dtype=float)
    return 0.5 ** (age / float(half_life))


def effective_observations(weights: np.ndarray) -> float:
    """Kish's effective sample size (Σw)² / Σw²."""
    w = np.asarray(weights, dtype=float)
    return float(w.sum() ** 2 / np.sum(w**2)) if w.size else 0.0


@dataclass(frozen=True)
class ExcludedFactor:
    code: str
    reason: str


@dataclass(frozen=True)
class DroppedDay:
    """A day of the window left out of the covariance, and why."""

    index: int
    date: str | None
    reason: str


@dataclass(frozen=True)
class FactorCovarianceEstimate:
    """Annualized factor covariance over ``factor_codes`` (kept factors only)."""

    factor_codes: tuple[str, ...]
    matrix: np.ndarray  # annualized, shrunk
    sample_matrix: np.ndarray  # annualized EWMA, before shrinkage
    observation_count: int  # days used
    effective_observations: float
    first_date: str | None
    last_date: str | None
    excluded_factors: tuple[ExcludedFactor, ...]
    parameters: dict[str, Any] = field(default_factory=dict)
    # Days of the window not used, each with its reason (a skipped regression
    # day, a factor missing that day, or a non-finite factor return).
    dropped_days: tuple[DroppedDay, ...] = ()

    @property
    def volatilities(self) -> np.ndarray:
        """Annualized factor volatilities (NaN for a non-positive variance)."""
        diag = np.diag(self.matrix)
        with np.errstate(invalid="ignore"):
            return np.where(diag >= 0, np.sqrt(np.abs(diag)), np.nan)

    def frame(self) -> pd.DataFrame:
        codes = list(self.factor_codes)
        return pd.DataFrame(self.matrix, index=codes, columns=codes)

    def volatility_series(self) -> pd.Series:
        return pd.Series(self.volatilities, index=list(self.factor_codes), dtype=float)

    def correlation_frame(self) -> pd.DataFrame:
        vol = self.volatilities
        with np.errstate(divide="ignore", invalid="ignore"):
            corr = self.matrix / np.outer(vol, vol)
        codes = list(self.factor_codes)
        return pd.DataFrame(corr, index=codes, columns=codes)


def covariance_parameters(
    *,
    half_life: float = DEFAULT_COVARIANCE_HALF_LIFE,
    shrinkage: float = DEFAULT_SHRINKAGE,
    annualization: int = ANNUALIZATION,
) -> dict[str, Any]:
    """The §10 parameters as recorded on a model version."""
    return {
        "covariance": "ewma",
        "covariance_half_life_days": float(half_life),
        "covariance_shrinkage": float(shrinkage),
        "covariance_shrinkage_target": SHRINKAGE_TARGET,
        "covariance_demeaned": "ewma-weighted mean",
        "annualization": int(annualization),
    }


def _dropped_reason(day: np.ndarray, codes: Sequence[str]) -> str:
    if np.isnan(day).all():
        return "no factor returns (the regression skipped the day)"
    parts = []
    missing = [c for c, v in zip(codes, day, strict=True) if np.isnan(v)]
    infinite = [c for c, v in zip(codes, day, strict=True) if np.isinf(v)]
    if missing:
        parts.append(f"no return for {', '.join(missing)}")
    if infinite:
        parts.append(f"non-finite return for {', '.join(infinite)}")
    return "; ".join(parts)


def estimate_factor_covariance(
    factor_returns: np.ndarray | pd.DataFrame,
    *,
    half_life: float = DEFAULT_COVARIANCE_HALF_LIFE,
    shrinkage: float = DEFAULT_SHRINKAGE,
    annualization: int = ANNUALIZATION,
    factor_codes: Sequence[str] | None = None,
    dates: Sequence | None = None,
) -> FactorCovarianceEstimate:
    """EWMA covariance of daily ``factor_returns`` (days x factors, oldest
    first, NaN where missing), shrunk toward the equal-weighted covariance of
    the same days and annualized.

    A DataFrame supplies its own factor codes and dates.
    """
    if isinstance(factor_returns, pd.DataFrame):
        if factor_codes is None:
            factor_codes = [str(c) for c in factor_returns.columns]
        if dates is None:
            index = factor_returns.index
            if isinstance(index, pd.DatetimeIndex):
                dates = [d.strftime("%Y-%m-%d") for d in index]
            else:
                dates = [str(d) for d in index]
        R = factor_returns.to_numpy(dtype=float)
    else:
        R = np.asarray(factor_returns, dtype=float)
    if R.ndim != 2:
        raise ValueError("factor_returns must be 2-D (days x factors)")
    n_days, n_fac = R.shape
    codes = (
        tuple(str(c) for c in factor_codes)
        if factor_codes is not None
        else tuple(f"F{k}" for k in range(n_fac))
    )
    if len(codes) != n_fac:
        raise ValueError(f"factor_codes has {len(codes)} labels for {n_fac} factors")
    if dates is not None and len(dates) != n_days:
        raise ValueError(f"dates has {len(dates)} labels for {n_days} days")
    if not (math.isfinite(shrinkage) and 0.0 <= shrinkage <= 1.0):
        raise ValueError(f"shrinkage must be in [0, 1], got {shrinkage!r}")
    if int(annualization) != annualization or annualization < 1:
        raise ValueError(f"annualization must be a positive integer, got {annualization!r}")
    weights_all = ewma_weights(n_days, half_life)

    finite = np.isfinite(R)
    keep = finite.any(axis=0)
    excluded = tuple(
        ExcludedFactor(code=codes[k], reason="no return on any day of the window")
        for k in np.flatnonzero(~keep)
    )
    if not keep.any():
        raise ValueError("no factor has a return in the window")
    Rk = R[:, keep]
    rows = np.flatnonzero(np.isfinite(Rk).all(axis=1))
    if rows.size < 2:
        raise ValueError(
            f"{rows.size} day(s) with every factor's return; covariance needs at least 2"
        )
    kept_codes = [c for c, k in zip(codes, keep, strict=True) if k]
    dropped = tuple(
        DroppedDay(
            index=int(t),
            date=None if dates is None else str(dates[t]),
            reason=_dropped_reason(Rk[t], kept_codes),
        )
        for t in np.flatnonzero(~np.isfinite(Rk).all(axis=1))
    )
    X = Rk[rows]
    w = weights_all[rows]  # age is measured from the window's last day
    sw = w.sum()
    mean = (w @ X) / sw
    D = X - mean
    denom = sw - np.sum(w**2) / sw
    sample = (D.T * w) @ D / denom
    sample = 0.5 * (sample + sample.T)
    # The target: the same days, equal weights, demeaned with their simple
    # mean and divided by n - 1.
    E = X - X.mean(axis=0)
    target = E.T @ E / (X.shape[0] - 1)
    target = 0.5 * (target + target.T)
    shrunk = (1.0 - shrinkage) * sample + shrinkage * target

    return FactorCovarianceEstimate(
        factor_codes=tuple(c for c, k in zip(codes, keep, strict=True) if k),
        matrix=shrunk * annualization,
        sample_matrix=sample * annualization,
        observation_count=int(rows.size),
        effective_observations=effective_observations(w),
        first_date=None if dates is None else str(dates[rows[0]]),
        last_date=None if dates is None else str(dates[rows[-1]]),
        excluded_factors=excluded,
        dropped_days=dropped,
        parameters=covariance_parameters(
            half_life=half_life, shrinkage=shrinkage, annualization=annualization
        ),
    )
