"""Exposure normalization and security/portfolio aggregation (Batch 1).

Exposures follow §8: descriptors are winsorized, median-filled and z-scored
over a cross-section, averaged into style scores (SIZE and LOW_VOLATILITY
inverted), then neutralized where the model says so, then sector dummies are
added.

Neutralization (the model's ``estimation_parameters["neutralize"]``, e.g.
``{"LIQUIDITY": "SIZE"}``): over the same cross-section, the factor's score is
regressed on the other factor's score by equal-weighted OLS with an
intercept, and the factor's exposure becomes the residual, z-scored again
with the residual's mean and standard deviation. So LIQUIDITY means
"liquidity beyond what size explains", and is uncorrelated with SIZE across
the cross-section it was fitted on. Average dollar volume and market cap are
nearly collinear among large caps (exposures correlate about -0.94 without
this), which let a factor-return regression split one size move between the
two and made their risk contributions large, opposite-signed and unstable.
The fit (slope, intercept, residual moments) is part of the fitted
standardization, so a security scored later is neutralized with the
cross-section's fit and moves no one else. Below ``MIN_CROSS_SECTION`` (5)
names, as for winsorizing, nothing is neutralized and the standardization
records why.
"""

from __future__ import annotations

import dataclasses
import math
from collections import defaultdict
from dataclasses import dataclass

from tradingagents.factor_intelligence.catalog import default_factor_definitions
from tradingagents.factor_intelligence.characteristics import (
    MIN_CROSS_SECTION,
    compute_characteristics,
    impute_with_median,
    mean_ignore_none,
    median_fill,
    winsor_bounds,
    winsorize,
    zscore_moments,
)
from tradingagents.factor_intelligence.schemas import (
    FactorDefinition,
    FactorModelVersion,
    PortfolioFactorExposure,
    SecurityFactorExposure,
    SecurityFundamentalSnapshot,
)
from tradingagents.portfolio.schemas import Portfolio

_SECTOR_MAP = {
    "technology": "SECTOR_TECHNOLOGY",
    "information technology": "SECTOR_TECHNOLOGY",
    "financial services": "SECTOR_FINANCIALS",
    "financials": "SECTOR_FINANCIALS",
    "healthcare": "SECTOR_HEALTHCARE",
    "health care": "SECTOR_HEALTHCARE",
    "energy": "SECTOR_ENERGY",
    "consumer cyclical": "SECTOR_CONSUMER",
    "consumer defensive": "SECTOR_CONSUMER",
    "consumer staples": "SECTOR_CONSUMER",
    "consumer discretionary": "SECTOR_CONSUMER",
    "industrials": "SECTOR_INDUSTRIALS",
    "utilities": "SECTOR_UTILITIES",
    "real estate": "SECTOR_REAL_ESTATE",
    "basic materials": "SECTOR_MATERIALS",
    "materials": "SECTOR_MATERIALS",
    "communication services": "SECTOR_COMMUNICATION",
}


def _sector_factor_code(sector: str | None) -> str:
    if not sector:
        return "SECTOR_OTHER"
    return _SECTOR_MAP.get(sector.strip().lower(), "SECTOR_OTHER")


def _composite(parts: list[float | None]) -> float | None:
    return mean_ignore_none(parts)


# Style factor -> the descriptors whose z-scores it averages.
_STYLE_COMPOSITES: dict[str, list[str]] = {
    "SIZE": ["LOG_MARKET_CAP"],  # invert later: small = high size factor
    "VALUE": ["BOOK_TO_PRICE", "EARNINGS_YIELD"],
    "GROWTH": ["REVENUE_GROWTH", "EARNINGS_GROWTH"],
    "MOMENTUM": ["MOMENTUM_12_1", "MOMENTUM_6M"],
    "QUALITY": ["ROE", "ROA", "GROSS_PROFITABILITY"],
    "LOW_VOLATILITY": ["HIST_VOLATILITY", "MARKET_BETA"],  # invert
    "LIQUIDITY": ["AVG_DOLLAR_VOLUME"],
    "DIVIDEND_YIELD": ["DIVIDEND_YIELD"],
    "MARKET": ["MARKET_BETA"],
}
# Style scores that are inverted after averaging.
_INVERTED = frozenset({"SIZE", "LOW_VOLATILITY"})


@dataclass(frozen=True)
class DescriptorStandardization:
    """How one descriptor is turned into a z-score, fitted on a cross-section.

    A value is clipped to ``bounds`` (None: the cross-section had fewer than 5
    values, so nothing is clipped), a missing value is filled with ``fill``
    (the cross-section's median), and the result is z-scored with ``moments``
    (None: fewer than 2 names, so every z-score is 0).
    """

    code: str
    bounds: tuple[float, float] | None
    fill: float
    moments: tuple[float, float] | None

    def zscore(self, value: float | None) -> float:
        if value is not None and not math.isfinite(value):
            value = None
        if value is not None and self.bounds is not None:
            lo, hi = self.bounds
            value = min(max(value, lo), hi)
        filled = self.fill if value is None else float(value)
        if self.moments is None:
            return 0.0
        mean, std = self.moments
        return (filled - mean) / std


@dataclass(frozen=True)
class FactorNeutralization:
    """``factor``'s score neutralized against ``against``'s, fitted on a
    cross-section of ``names`` securities.

    Equal-weighted OLS with intercept of the factor's score s on the other
    factor's score a: s = intercept + slope * a + residual. The factor's
    exposure is the residual z-scored with ``residual_moments`` (its mean and
    population standard deviation over the cross-section).

    When ``skipped_reason`` is set (fewer than ``MIN_CROSS_SECTION`` names),
    nothing was fitted and the score is left as it is.
    """

    factor: str
    against: str
    names: int
    intercept: float | None = None
    slope: float | None = None
    residual_moments: tuple[float, float] | None = None
    skipped_reason: str | None = None

    @property
    def applied(self) -> bool:
        return self.skipped_reason is None

    def neutralize(self, score: float, against_score: float) -> float:
        if not self.applied or self.intercept is None or self.slope is None:
            return score
        residual = score - self.intercept - self.slope * against_score
        if self.residual_moments is None:
            return 0.0
        mean, std = self.residual_moments
        return (residual - mean) / std


def fit_neutralization(
    factor: str, against: str, scores: list[float], against_scores: list[float]
) -> FactorNeutralization:
    """Fit ``factor``'s neutralization against ``against`` on one cross-section
    (``scores[i]`` and ``against_scores[i]`` belong to the same security)."""
    if len(scores) != len(against_scores):
        raise ValueError("scores and against_scores must have one value per security")
    n = len(scores)
    if n < MIN_CROSS_SECTION:
        return FactorNeutralization(
            factor=factor,
            against=against,
            names=n,
            skipped_reason=(
                f"{n} names in the cross-section, fewer than {MIN_CROSS_SECTION}: "
                f"{factor} is not neutralized against {against}"
            ),
        )
    mean_a = sum(against_scores) / n
    mean_s = sum(scores) / n
    var_a = sum((a - mean_a) ** 2 for a in against_scores) / n
    cov = sum((a - mean_a) * (v - mean_s) for a, v in zip(against_scores, scores, strict=True)) / n
    # A constant ``against`` explains nothing (zscore_moments' tolerance).
    slope = cov / var_a if var_a > 1e-12 else 0.0
    intercept = mean_s - slope * mean_a
    residuals = [v - intercept - slope * a for v, a in zip(scores, against_scores, strict=True)]
    return FactorNeutralization(
        factor=factor,
        against=against,
        names=n,
        intercept=intercept,
        slope=slope,
        residual_moments=zscore_moments(residuals),
    )


@dataclass(frozen=True)
class ExposureStandardization:
    """Per-descriptor clip points, fill values, means and standard deviations
    of the cross-section they were fitted on (``symbols``), and the
    neutralizations fitted on the same cross-section, applied in order."""

    descriptors: dict[str, DescriptorStandardization]
    symbols: tuple[str, ...]
    winsorize_pct: float
    neutralizations: tuple[FactorNeutralization, ...] = ()

    def descriptor_zscores(self, row: dict[str, float | None]) -> dict[str, float]:
        """One security's descriptor z-scores (``row``: descriptor -> raw value)."""
        return {
            code: float(desc.zscore(row.get(code)) or 0.0)
            for code, desc in self.descriptors.items()
        }

    def style_scores(self, zscores: dict[str, float]) -> dict[str, float]:
        """One security's style scores, neutralized: its style exposures."""
        scores = _style_scores(zscores)
        for fit in self.neutralizations:
            scores[fit.factor] = fit.neutralize(scores[fit.factor], scores[fit.against])
        return scores


def _style_scores(zscores: dict[str, float]) -> dict[str, float]:
    """Style composites from descriptor z-scores, before neutralization."""
    scores: dict[str, float] = {}
    for factor_code, desc_list in _STYLE_COMPOSITES.items():
        score = _composite([zscores.get(d) for d in desc_list])
        if score is None:
            score = 0.0
        # Size: smaller caps -> higher Size score (invert log cap).
        # Low vol: lower vol/beta -> higher Low Volatility score.
        if factor_code in _INVERTED:
            score = -score
        scores[factor_code] = float(score)
    return scores


def neutralization_pairs(model: FactorModelVersion) -> list[tuple[str, str]]:
    """(factor, against) pairs the model neutralizes, in order."""
    pairs = list((model.estimation_parameters or {}).get("neutralize", {}).items())
    for factor, against in pairs:
        unknown = {factor, against} - set(_STYLE_COMPOSITES)
        if unknown or factor == against:
            raise ValueError(f"cannot neutralize {factor!r} against {against!r}")
    return pairs


def _characteristic_rows(
    snapshots: list[SecurityFundamentalSnapshot], model: FactorModelVersion
) -> list[dict[str, float | None]]:
    return [
        {
            c.descriptor_code: c.raw_value
            for c in compute_characteristics(s, model_version_id=model.id or "")
        }
        for s in snapshots
    ]


def fit_exposure_standardization(
    snapshots: list[SecurityFundamentalSnapshot],
    *,
    model: FactorModelVersion,
    winsorize_pct: float = 0.025,
) -> ExposureStandardization:
    """Fit the descriptor standardization on ``snapshots``' cross-section, and
    the model's neutralizations (``neutralization_pairs``) on the same one."""
    char_rows = _characteristic_rows(snapshots, model)
    descriptors: dict[str, DescriptorStandardization] = {}
    for code in sorted({k for row in char_rows for k in row}):
        raw = [row.get(code) for row in char_rows]
        clipped = winsorize(raw, pct=winsorize_pct)
        filled = impute_with_median(clipped)
        descriptors[code] = DescriptorStandardization(
            code=code,
            bounds=winsor_bounds(raw, pct=winsorize_pct),
            fill=median_fill(clipped),
            moments=zscore_moments(filled),
        )
    standardization = ExposureStandardization(
        descriptors=descriptors,
        symbols=tuple(s.symbol for s in snapshots),
        winsorize_pct=winsorize_pct,
    )
    # Neutralize over the same cross-section, each fit on the scores the
    # earlier fits left (as ``style_scores`` applies them).
    scores = [_style_scores(standardization.descriptor_zscores(row)) for row in char_rows]
    fits: list[FactorNeutralization] = []
    for factor, against in neutralization_pairs(model):
        fit = fit_neutralization(
            factor, against, [r[factor] for r in scores], [r[against] for r in scores]
        )
        fits.append(fit)
        for r in scores:
            r[factor] = fit.neutralize(r[factor], r[against])
    return dataclasses.replace(standardization, neutralizations=tuple(fits))


def standardize_security_exposures(
    snapshots: list[SecurityFundamentalSnapshot],
    *,
    model: FactorModelVersion,
    standardization: ExposureStandardization,
) -> list[SecurityFactorExposure]:
    """Exposures of ``snapshots`` z-scored with an already fitted cross-section.

    Each security is standardized on its own against ``standardization``, so
    adding a security (e.g. a holding outside the estimation universe) never
    moves anyone else's exposures.
    """
    factors = {f.code: f for f in (model.factor_definitions or default_factor_definitions())}
    out: list[SecurityFactorExposure] = []
    for snap, row in zip(snapshots, _characteristic_rows(snapshots, model), strict=True):
        scores = standardization.style_scores(standardization.descriptor_zscores(row))
        out.extend(_security_exposure_rows(snap, scores, factors=factors, model=model))
    return out


def build_security_exposures(
    snapshots: list[SecurityFundamentalSnapshot],
    *,
    model: FactorModelVersion,
    winsorize_pct: float = 0.025,
) -> list[SecurityFactorExposure]:
    """Build cross-sectionally standardized exposures for a universe."""
    if not snapshots:
        return []
    standardization = fit_exposure_standardization(
        snapshots, model=model, winsorize_pct=winsorize_pct
    )
    return standardize_security_exposures(
        snapshots, model=model, standardization=standardization
    )


def _security_exposure_rows(
    snap: SecurityFundamentalSnapshot,
    style_scores: dict[str, float],
    *,
    factors: dict[str, FactorDefinition],
    model: FactorModelVersion,
) -> list[SecurityFactorExposure]:
    """Style exposure rows from (neutralized) style scores, then binary sector rows."""
    out: list[SecurityFactorExposure] = []
    conf = snap.source_quality
    for factor_code, score in style_scores.items():
        factor = factors.get(factor_code)
        if factor is None or not factor.id:
            continue
        out.append(
            SecurityFactorExposure(
                model_version_id=model.id or "",
                effective_date=snap.as_of,
                security_id=snap.symbol,
                symbol=snap.symbol,
                factor_id=factor.id,
                factor_code=factor.code,
                raw_value=score,
                normalized_exposure=float(score),
                confidence=conf,
                source_quality=snap.source_quality,
            )
        )
    # Sector binary
    sector_code = _sector_factor_code(snap.sector)
    for code, factor in factors.items():
        if factor.category.value != "sector" or not factor.id:
            continue
        exposure = 1.0 if code == sector_code else 0.0
        out.append(
            SecurityFactorExposure(
                model_version_id=model.id or "",
                effective_date=snap.as_of,
                security_id=snap.symbol,
                symbol=snap.symbol,
                factor_id=factor.id,
                factor_code=factor.code,
                raw_value=exposure,
                normalized_exposure=exposure,
                confidence=conf if snap.sector else 0.4,
                source_quality=snap.source_quality,
            )
        )
    return out


def aggregate_portfolio_exposures(
    *,
    portfolio: Portfolio,
    security_exposures: list[SecurityFactorExposure],
    model: FactorModelVersion,
    workspace_id: str,
    portfolio_id: str,
    effective_date: str,
    benchmark_exposures: dict[str, float] | None = None,
) -> tuple[list[PortfolioFactorExposure], float, list[str]]:
    """Weight-average security exposures to portfolio factor exposures."""
    weights = portfolio.weights()
    by_symbol: dict[str, list[SecurityFactorExposure]] = defaultdict(list)
    for exp in security_exposures:
        by_symbol[exp.symbol].append(exp)

    modeled = [s for s in weights if s in by_symbol]
    unmodeled = sorted(s for s in weights if s not in by_symbol)
    modeled_weight = sum(weights[s] for s in modeled)
    coverage = float(modeled_weight) if weights else 0.0

    factors = {f.code: f for f in model.factor_definitions}
    # factor_code -> weighted sum
    accum: dict[str, float] = defaultdict(float)
    contrib: dict[str, list[str]] = defaultdict(list)
    for symbol in modeled:
        w = weights[symbol]
        # renormalize within modeled book so exposures are interpretable when coverage < 1
        wn = w / modeled_weight if modeled_weight > 0 else 0.0
        for exp in by_symbol[symbol]:
            accum[exp.factor_code] += wn * exp.normalized_exposure
            if abs(exp.normalized_exposure) > 0.25:
                contrib[exp.factor_code].append(symbol)

    out: list[PortfolioFactorExposure] = []
    for code, value in sorted(accum.items()):
        factor = factors.get(code)
        if factor is None or not factor.id:
            continue
        bench = (benchmark_exposures or {}).get(code)
        active = (value - bench) if bench is not None else None
        out.append(
            PortfolioFactorExposure(
                portfolio_id=portfolio_id,
                workspace_id=workspace_id,
                model_version_id=model.id or "",
                effective_date=effective_date,
                factor_id=factor.id,
                factor_code=factor.code,
                factor_name=factor.name,
                category=factor.category,
                portfolio_exposure=round(value, 6),
                benchmark_exposure=None if bench is None else round(bench, 6),
                active_exposure=None if active is None else round(active, 6),
                coverage=round(coverage, 6),
                contributing_symbols=sorted(set(contrib.get(code, [])))[:12],
            )
        )
    return out, coverage, unmodeled
