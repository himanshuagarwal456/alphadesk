"""Portfolio risk decomposition (§14, Batch 2).

Pure numpy. Given a book's holding weights, the holdings' factor exposures,
the factor covariance and the holdings' specific variances, split the book's
modeled risk into common-factor and specific parts, and attribute it to each
factor and to each holding.

The model is the usual linear factor model::

    Σ = X F Xᵀ + D

    total variance    σ²   = wᵀ Σ w = bᵀ F b + Σᵢ wᵢ² dᵢ,   b = Xᵀ w
    factor variance        = bᵀ F b
    specific variance      = Σᵢ wᵢ² dᵢ

Contributions use the Euler split of volatility, so they add up to σ:

    factor j:   marginal = (F b)ⱼ / σ,   component = bⱼ (F b)ⱼ / σ
    specific:                            component = Σᵢ wᵢ² dᵢ / σ
    holding i:  marginal = (Σ w)ᵢ / σ,   component = wᵢ (Σ w)ᵢ / σ
    % of total = component / σ

Units follow the inputs: pass an annualized factor covariance and annualized
specific variances and every variance, volatility and contribution here is
annualized.

Weights are market value / NAV, where NAV includes cash. Cash is not a
holding: it carries no risk and only enters through NAV. Shorts have
negative weights. Coverage is by gross weight: Σ|w| of modeled holdings over
Σ|w| of all holdings.

Nothing here is persisted: the decomposition is cheap, and only the model and
per-symbol specific risk are cached.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

RECONCILIATION_TOLERANCE = 1e-6


@dataclass(frozen=True)
class FactorRiskContribution:
    factor_id: str
    exposure: float
    marginal_risk: float
    component_risk: float
    percentage_of_total_risk: float


@dataclass(frozen=True)
class SpecificRiskContribution:
    variance: float
    component_risk: float
    percentage_of_total_risk: float


@dataclass(frozen=True)
class SecurityRiskContribution:
    security_id: str
    portfolio_weight: float
    marginal_risk: float
    component_risk: float
    percentage_of_total_risk: float


@dataclass(frozen=True)
class RiskDecomposition:
    total_variance: float
    total_volatility: float
    factor_variance: float
    specific_variance: float
    coverage: float
    factor_contributions: list[FactorRiskContribution]
    specific_contribution: SpecificRiskContribution
    holding_contributions: list[SecurityRiskContribution]
    # Largest of the four reconciliation gaps: |Σ factor components + specific
    # component − σ|, |Σ holding components − σ|, and each percentage column's
    # |Σ % − 1|. Zero-risk books have no percentages to reconcile.
    reconciliation_residual: float
    reconciliation_tolerance: float

    @property
    def factor_share(self) -> float:
        return self.factor_variance / self.total_variance if self.total_variance > 0 else 0.0

    @property
    def specific_share(self) -> float:
        return self.specific_variance / self.total_variance if self.total_variance > 0 else 0.0

    @property
    def reconciled(self) -> bool:
        return self.reconciliation_residual <= self.reconciliation_tolerance


def holding_weights(market_values: Sequence[float], cash: float = 0.0) -> np.ndarray:
    """Weights as market value / NAV, with NAV = Σ market values + cash.

    Shorts are negative market values and come out as negative weights. Cash
    is part of NAV but is not a holding, so it gets no weight of its own.
    """
    mv = np.asarray(market_values, dtype=float).reshape(-1)
    if not np.all(np.isfinite(mv)) or not np.isfinite(cash):
        raise ValueError("market values and cash must be finite")
    nav = float(mv.sum() + cash)
    if nav <= 0:
        raise ValueError(f"NAV must be positive to weight a book, got {nav}")
    return mv / nav


def gross_coverage(
    modeled_weights: Sequence[float], unmodeled_weights: Sequence[float] = ()
) -> float:
    """Σ|w| of modeled holdings / Σ|w| of all holdings. A book with no holdings is 0."""
    modeled = float(np.abs(np.asarray(modeled_weights, dtype=float)).sum())
    unmodeled = float(np.abs(np.asarray(unmodeled_weights, dtype=float)).sum())
    gross = modeled + unmodeled
    return modeled / gross if gross > 0 else 0.0


def decompose_portfolio_risk(
    weights: Sequence[float],
    exposures: np.ndarray | Sequence[Sequence[float]],
    factor_covariance: np.ndarray | Sequence[Sequence[float]],
    specific_variances: Sequence[float],
    *,
    factor_ids: Sequence[str] | None = None,
    security_ids: Sequence[str] | None = None,
    unmodeled_weights: Sequence[float] | Mapping[str, float] = (),
    tolerance: float = RECONCILIATION_TOLERANCE,
) -> RiskDecomposition:
    """Decompose a book's modeled risk by factor and by holding (§14).

    ``weights`` (n,) are the modeled holdings' market value / NAV.
    ``exposures`` (n, k) are their factor exposures, ``factor_covariance``
    (k, k) the factor covariance and ``specific_variances`` (n,) their
    specific variances, in the same (e.g. annualized) units.
    ``unmodeled_weights`` are the weights of holdings left out of the model;
    they count only toward coverage.
    """
    w = np.asarray(weights, dtype=float).reshape(-1)
    n = w.shape[0]
    F = np.asarray(factor_covariance, dtype=float)
    X = np.asarray(exposures, dtype=float)
    if n == 0 and X.size == 0 and F.ndim == 2:
        X = X.reshape(0, F.shape[0])  # an empty book: [] carries no factor count
    d = np.asarray(specific_variances, dtype=float).reshape(-1)

    if X.ndim != 2 or X.shape[0] != n:
        raise ValueError(f"exposures must be ({n}, k), got {X.shape}")
    k = X.shape[1]
    if F.shape != (k, k):
        raise ValueError(f"factor_covariance must be ({k}, {k}), got {F.shape}")
    if d.shape != (n,):
        raise ValueError(f"specific_variances must be ({n},), got {d.shape}")
    for name, arr in (("weights", w), ("exposures", X), ("factor_covariance", F),
                      ("specific_variances", d)):
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name} must be finite")
    if isinstance(unmodeled_weights, Mapping):
        unmodeled = list(unmodeled_weights.values())
    else:
        unmodeled = list(unmodeled_weights)
    if not np.all(np.isfinite(np.asarray(unmodeled, dtype=float))):
        raise ValueError("unmodeled_weights must be finite")
    if np.any(d < 0):
        raise ValueError("specific_variances must be non-negative")
    if not np.allclose(F, F.T, rtol=0.0, atol=1e-12):
        raise ValueError("factor_covariance must be symmetric")

    fids = list(factor_ids) if factor_ids is not None else [f"F{j}" for j in range(k)]
    sids = list(security_ids) if security_ids is not None else [f"S{i}" for i in range(n)]
    if len(fids) != k:
        raise ValueError(f"factor_ids must have {k} entries, got {len(fids)}")
    if len(sids) != n:
        raise ValueError(f"security_ids must have {n} entries, got {len(sids)}")

    b = X.T @ w  # portfolio factor exposures (k,)
    Fb = F @ b
    factor_var = float(b @ Fb)
    specific_var = float((w * w * d).sum())
    # Σ w without forming Σ: X (F b) + D w
    sigma_w = X @ Fb + d * w
    total_var = factor_var + specific_var
    if total_var < 0:
        # Only reachable with a non-PSD covariance; clamp float noise, reject the rest.
        if total_var < -1e-12:
            raise ValueError(f"total variance is negative ({total_var}); covariance is not PSD")
        total_var = 0.0
    vol = float(np.sqrt(total_var))

    if vol > 0:
        f_marginal = Fb / vol
        f_component = b * Fb / vol
        spec_component = specific_var / vol
        h_marginal = sigma_w / vol
        h_component = w * sigma_w / vol
        f_pct = f_component / vol
        spec_pct = spec_component / vol
        h_pct = h_component / vol
        residual = max(
            abs(float(f_component.sum()) + spec_component - vol),
            abs(float(h_component.sum()) - vol),
            abs(float(f_pct.sum()) + spec_pct - 1.0),
            abs(float(h_pct.sum()) - 1.0),
        )
    else:
        # A riskless book (all cash, or zero weights): nothing to attribute.
        f_marginal = f_component = f_pct = np.zeros(k)
        h_marginal = h_component = h_pct = np.zeros(n)
        spec_component = spec_pct = 0.0
        residual = 0.0

    return RiskDecomposition(
        total_variance=float(total_var),
        total_volatility=vol,
        factor_variance=factor_var,
        specific_variance=specific_var,
        coverage=gross_coverage(w, unmodeled),
        factor_contributions=[
            FactorRiskContribution(
                factor_id=fids[j],
                exposure=float(b[j]),
                marginal_risk=float(f_marginal[j]),
                component_risk=float(f_component[j]),
                percentage_of_total_risk=float(f_pct[j]),
            )
            for j in range(k)
        ],
        specific_contribution=SpecificRiskContribution(
            variance=specific_var,
            component_risk=float(spec_component),
            percentage_of_total_risk=float(spec_pct),
        ),
        holding_contributions=[
            SecurityRiskContribution(
                security_id=sids[i],
                portfolio_weight=float(w[i]),
                marginal_risk=float(h_marginal[i]),
                component_risk=float(h_component[i]),
                percentage_of_total_risk=float(h_pct[i]),
            )
            for i in range(n)
        ],
        reconciliation_residual=float(residual),
        reconciliation_tolerance=float(tolerance),
    )
