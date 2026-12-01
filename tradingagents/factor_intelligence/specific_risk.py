"""Security-specific risk (§11, Batch 2).

``estimate_specific_risk`` turns the daily residuals of §9
(``FactorReturnEstimate.residuals``) into each security's annualized
specific variance and volatility. Pure numpy.

- Exponentially weighted mean of squared residuals (zero mean), half-life
  180 days; a day ``a`` trading days before the window's last day has weight
  0.5 ** (a / half_life).
- Leverage correction: each day's squared residual is divided by
  (1 - h_ii), h_ii being the name's diagonal of that day's WLS hat matrix
  (``FactorReturnEstimate.leverage``). With 50 names and ~19 factors the
  regression absorbs a large share of a heavily weighted name's own noise
  (h_ii reaches ~0.8 for the biggest caps), so raw residuals understate its
  specific risk; under the WLS variance assumption E[e²] = (1 - h_ii) σ², and
  the correction removes that bias. A day with h_ii above ``max_leverage``
  (0.99) says next to nothing about the name and is not counted. Residuals
  computed outside the regression (a holding scored against the model's
  factor returns) have no leverage: pass ``leverage=None``.
- Fewer than ``min_observations`` (60) residuals: "insufficient history", no
  estimate.
- Confidence = min(1, observations / ``full_confidence_observations`` (252)).
  The estimate is shrunk toward its sector's median specific variance by
  (1 - confidence): σ² = c · σ²_ewma + (1 - c) · median. The median is over
  the sector's names with an estimate (before shrinkage); a security without
  a sector, or whose sector has none, uses the median over every name with an
  estimate.
- Annualized ×252.

``ShrinkageTargets`` can be passed in, so a holding outside the universe is
shrunk toward the universe's medians, not its own book's.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from tradingagents.factor_intelligence.covariance import ANNUALIZATION, ewma_weights

DEFAULT_SPECIFIC_HALF_LIFE = 180.0
DEFAULT_MIN_OBSERVATIONS = 60
DEFAULT_FULL_CONFIDENCE_OBSERVATIONS = 252
DEFAULT_MAX_LEVERAGE = 0.99

ESTIMATED = "estimated"
INSUFFICIENT_HISTORY = "insufficient_history"


@dataclass(frozen=True)
class ShrinkageTargets:
    """Daily specific variances that estimates are shrunk toward."""

    by_sector: dict[str, float]
    overall: float

    def target(self, sector: str | None) -> tuple[float, str]:
        if sector is not None and sector in self.by_sector:
            return self.by_sector[sector], "sector_median"
        return self.overall, "universe_median"


@dataclass(frozen=True)
class SecuritySpecificRisk:
    """One security's specific risk. Variances and volatility are annualized;
    every estimate field is None when ``status`` is insufficient history."""

    symbol: str
    sector: str | None
    status: str  # ESTIMATED | INSUFFICIENT_HISTORY
    observation_count: int
    confidence: float
    ewma_variance: float | None  # before shrinkage
    shrinkage_target: float | None
    shrinkage_target_source: str | None  # "sector_median" | "universe_median"
    specific_variance: float | None
    specific_volatility: float | None
    reason: str | None = None

    @property
    def estimated(self) -> bool:
        return self.status == ESTIMATED


@dataclass(frozen=True)
class SpecificRiskEstimate:
    securities: tuple[SecuritySpecificRisk, ...]
    targets: ShrinkageTargets  # daily variances
    parameters: dict[str, Any] = field(default_factory=dict)

    def get(self, symbol: str) -> SecuritySpecificRisk | None:
        for sec in self.securities:
            if sec.symbol == symbol:
                return sec
        return None

    @property
    def estimated(self) -> tuple[SecuritySpecificRisk, ...]:
        return tuple(s for s in self.securities if s.estimated)

    @property
    def insufficient_history(self) -> tuple[SecuritySpecificRisk, ...]:
        return tuple(s for s in self.securities if not s.estimated)

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    "sector": s.sector,
                    "status": s.status,
                    "observation_count": s.observation_count,
                    "confidence": s.confidence,
                    "ewma_variance": s.ewma_variance,
                    "shrinkage_target": s.shrinkage_target,
                    "shrinkage_target_source": s.shrinkage_target_source,
                    "specific_variance": s.specific_variance,
                    "specific_volatility": s.specific_volatility,
                }
                for s in self.securities
            ],
            index=[s.symbol for s in self.securities],
        )

    def volatility_series(self) -> pd.Series:
        """Annualized specific vol of each security (NaN without an estimate)."""
        return pd.Series(
            {
                s.symbol: (s.specific_volatility if s.estimated else math.nan)
                for s in self.securities
            },
            dtype=float,
        )


def specific_risk_parameters(
    *,
    half_life: float = DEFAULT_SPECIFIC_HALF_LIFE,
    min_observations: int = DEFAULT_MIN_OBSERVATIONS,
    full_confidence_observations: int = DEFAULT_FULL_CONFIDENCE_OBSERVATIONS,
    annualization: int = ANNUALIZATION,
    max_leverage: float = DEFAULT_MAX_LEVERAGE,
) -> dict[str, Any]:
    """The §11 parameters as recorded on a model version."""
    return {
        "specific_risk": "ewma of squared residuals (zero mean)",
        "specific_half_life_days": float(half_life),
        "specific_min_observations": int(min_observations),
        "specific_full_confidence_observations": int(full_confidence_observations),
        "specific_confidence": "min(1, observations / full_confidence_observations)",
        "specific_shrinkage": "toward sector median specific variance by (1 - confidence)",
        "specific_leverage_correction": "squared residual / (1 - h_ii), WLS hat matrix",
        "specific_max_leverage": float(max_leverage),
        "annualization": int(annualization),
    }


def _median(values: list[float]) -> float:
    return float(np.median(values)) if values else math.nan


def shrinkage_targets(
    daily_variances: Mapping[str, float], sectors: Mapping[str, str | None]
) -> ShrinkageTargets:
    """Sector and overall medians of ``daily_variances`` (symbol -> variance)."""
    by_sector: dict[str, list[float]] = {}
    for symbol, var in daily_variances.items():
        sector = sectors.get(symbol)
        if sector is not None:
            by_sector.setdefault(sector, []).append(var)
    return ShrinkageTargets(
        by_sector={k: _median(v) for k, v in by_sector.items()},
        overall=_median(list(daily_variances.values())),
    )


def estimate_specific_risk(
    residuals: np.ndarray | pd.DataFrame,
    sectors: Sequence[str | None] | Mapping[str, str | None],
    *,
    leverage: np.ndarray | pd.DataFrame | None = None,
    symbols: Sequence[str] | None = None,
    half_life: float = DEFAULT_SPECIFIC_HALF_LIFE,
    min_observations: int = DEFAULT_MIN_OBSERVATIONS,
    full_confidence_observations: int = DEFAULT_FULL_CONFIDENCE_OBSERVATIONS,
    annualization: int = ANNUALIZATION,
    max_leverage: float = DEFAULT_MAX_LEVERAGE,
    targets: ShrinkageTargets | None = None,
) -> SpecificRiskEstimate:
    """Specific risk of each column of ``residuals`` (days x securities, oldest
    first, NaN where a security has no residual).

    ``sectors`` is one sector code per security (or symbol -> sector). The
    shrinkage targets are the medians of these securities' own estimates
    unless ``targets`` is given.
    """
    if isinstance(residuals, pd.DataFrame):
        if symbols is None:
            symbols = [str(c) for c in residuals.columns]
        E = residuals.to_numpy(dtype=float)
    else:
        E = np.asarray(residuals, dtype=float)
    if E.ndim != 2:
        raise ValueError("residuals must be 2-D (days x securities)")
    n_days, n_sec = E.shape
    syms = tuple(str(s) for s in symbols) if symbols is not None else tuple(
        f"S{i}" for i in range(n_sec)
    )
    if len(syms) != n_sec:
        raise ValueError(f"symbols has {len(syms)} labels for {n_sec} securities")
    if isinstance(sectors, Mapping):
        sector_of = {s: sectors.get(s) for s in syms}
    else:
        if len(sectors) != n_sec:
            raise ValueError(f"sectors has {len(sectors)} entries for {n_sec} securities")
        sector_of = dict(zip(syms, sectors, strict=True))
    if int(min_observations) != min_observations or min_observations < 1:
        raise ValueError(f"min_observations must be a positive integer, got {min_observations!r}")
    if full_confidence_observations < 1:
        raise ValueError("full_confidence_observations must be positive")
    if int(annualization) != annualization or annualization < 1:
        raise ValueError(f"annualization must be a positive integer, got {annualization!r}")
    if not (0.0 <= max_leverage < 1.0):
        raise ValueError(f"max_leverage must be in [0, 1), got {max_leverage!r}")

    sq = E**2
    if leverage is not None:
        H = leverage.to_numpy(dtype=float) if isinstance(leverage, pd.DataFrame) else (
            np.asarray(leverage, dtype=float)
        )
        if H.shape != E.shape:
            raise ValueError(f"leverage has shape {H.shape}, residuals {E.shape}")
        usable = np.isfinite(E) & np.isfinite(H) & (H >= 0) & np.less_equal(H, max_leverage)
        with np.errstate(divide="ignore", invalid="ignore"):
            sq = np.where(usable, sq / (1.0 - H), np.nan)
    else:
        usable = np.isfinite(E)

    weights = ewma_weights(n_days, half_life)
    obs = usable.sum(axis=0)
    raw: dict[str, float] = {}
    for j, symbol in enumerate(syms):
        if obs[j] >= min_observations:
            w = weights[usable[:, j]]
            raw[symbol] = float(np.sum(w * sq[usable[:, j], j]) / w.sum())

    if targets is None:
        targets = shrinkage_targets(raw, sector_of)

    out: list[SecuritySpecificRisk] = []
    for j, symbol in enumerate(syms):
        n = int(obs[j])
        confidence = min(1.0, n / float(full_confidence_observations))
        sector = sector_of.get(symbol)
        if symbol not in raw:
            out.append(
                SecuritySpecificRisk(
                    symbol=symbol,
                    sector=sector,
                    status=INSUFFICIENT_HISTORY,
                    observation_count=n,
                    confidence=confidence,
                    ewma_variance=None,
                    shrinkage_target=None,
                    shrinkage_target_source=None,
                    specific_variance=None,
                    specific_volatility=None,
                    reason=f"{n} residuals, fewer than the minimum {int(min_observations)}",
                )
            )
            continue
        target, source = targets.target(sector)
        if not math.isfinite(target):  # no name anywhere to shrink toward
            target, source = raw[symbol], "own estimate"
        daily = confidence * raw[symbol] + (1.0 - confidence) * target
        annual = daily * annualization
        out.append(
            SecuritySpecificRisk(
                symbol=symbol,
                sector=sector,
                status=ESTIMATED,
                observation_count=n,
                confidence=confidence,
                ewma_variance=raw[symbol] * annualization,
                shrinkage_target=target * annualization,
                shrinkage_target_source=source,
                specific_variance=annual,
                specific_volatility=math.sqrt(annual),
            )
        )

    return SpecificRiskEstimate(
        securities=tuple(out),
        targets=targets,
        parameters=specific_risk_parameters(
            half_life=half_life,
            min_observations=min_observations,
            full_confidence_observations=full_confidence_observations,
            annualization=annualization,
            max_leverage=max_leverage,
        ),
    )


def sectors_from_exposures(
    exposures: np.ndarray | pd.DataFrame, factor_codes: Sequence[str] | None = None
) -> list[str | None]:
    """Each row's sector: the ``SECTOR_*`` column it loads on (None if none)."""
    if isinstance(exposures, pd.DataFrame):
        codes = [str(c) for c in exposures.columns]
        X = exposures.to_numpy(dtype=float)
    else:
        if factor_codes is None:
            raise ValueError("factor_codes are needed with an exposure array")
        codes = [str(c) for c in factor_codes]
        X = np.asarray(exposures, dtype=float)
    sector_cols = [k for k, c in enumerate(codes) if c.startswith("SECTOR_")]
    out: list[str | None] = []
    for row in X:
        hits = [k for k in sector_cols if row[k] != 0]
        out.append(codes[max(hits, key=lambda k: abs(row[k]))] if hits else None)
    return out


def estimate_universe_specific_risk(
    estimate,
    universe,
    *,
    half_life: float = DEFAULT_SPECIFIC_HALF_LIFE,
    min_observations: int = DEFAULT_MIN_OBSERVATIONS,
    full_confidence_observations: int = DEFAULT_FULL_CONFIDENCE_OBSERVATIONS,
    annualization: int = ANNUALIZATION,
    max_leverage: float = DEFAULT_MAX_LEVERAGE,
) -> SpecificRiskEstimate:
    """Specific risk of the estimation universe from a ``FactorReturnEstimate``
    run on ``universe`` (a ``UniverseExposures``), leverage-corrected."""
    if estimate.symbols is not None and tuple(estimate.symbols) != tuple(universe.symbols):
        raise ValueError("the factor-return estimate was not run on this universe")
    return estimate_specific_risk(
        estimate.residuals,
        sectors_from_exposures(universe.matrix, universe.factor_codes),
        leverage=estimate.leverage,
        symbols=universe.symbols,
        half_life=half_life,
        min_observations=min_observations,
        full_confidence_observations=full_confidence_observations,
        annualization=annualization,
        max_leverage=max_leverage,
    )
