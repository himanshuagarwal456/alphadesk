"""Versioned risk models (Batch 2): parameters, version ids, estimation and
the rows a version stores.

A risk model is a ``FactorModelVersion`` (§12's single versioned entity)
named ``alphadesk-us-equity-risk-v1`` with methodology
``factor-intelligence-batch2``. Every parameter that shapes its numbers is in
``estimation_parameters``, and its id is derived from the name, methodology,
effective date, price source and a hash of those parameters, so the same
inputs always name the same version and changed parameters name a new one.

``estimate_risk_model`` runs the §9-§11 estimators on one price history and
returns everything a version stores; the service
(``FactorIntelligenceService.ensure_risk_model``) persists it, validates it
(§23) and activates it. This module holds no state and touches no database.

The stored factor covariance is made positive semidefinite: when its smallest
eigenvalue is negative (float noise, at most the §23 tolerance on a version
that passes validation), negative eigenvalues are clipped to zero. The §23
checks run on the matrix as estimated, so a materially non-PSD covariance
still fails validation and never becomes active.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from tradingagents.factor_intelligence.backtest import (
    backtest_error_report,
    backtest_parameters,
    backtest_report,
)
from tradingagents.factor_intelligence.catalog import NEUTRALIZE, default_factor_definitions
from tradingagents.factor_intelligence.covariance import (
    FactorCovarianceEstimate,
    covariance_parameters,
    estimate_factor_covariance,
)
from tradingagents.factor_intelligence.factor_returns import (
    FIXED_EXPOSURES_DISCLOSURE,
    FactorReturnEstimate,
    UniverseExposures,
    estimate_universe_factor_returns,
    estimation_parameters,
    fixture_universe_exposures,
)
from tradingagents.factor_intelligence.prices import (
    DEFAULT_WINDOW,
    LIVE_UNIVERSE_SHARE,
    PriceHistory,
    default_min_history,
)
from tradingagents.factor_intelligence.risk_decomposition import RECONCILIATION_TOLERANCE
from tradingagents.factor_intelligence.schemas import (
    FactorModelVersion,
    ModelStatus,
    _stable_id,
)
from tradingagents.factor_intelligence.specific_risk import (
    SpecificRiskEstimate,
    estimate_universe_specific_risk,
    specific_risk_parameters,
)
from tradingagents.factor_intelligence.universe import ESTIMATION_UNIVERSE
from tradingagents.factor_intelligence.validation import (
    DEFAULT_THRESHOLDS,
    ValidationCheck,
    ValidationReport,
    ValidationThresholds,
    json_safe,
    validate_risk_model,
)

RISK_MODEL_NAME = "alphadesk-us-equity-risk-v1"
RISK_MODEL_VERSION = "1.0.0"
RISK_METHODOLOGY_VERSION = "factor-intelligence-batch2"
RISK_UNIVERSE = "us_equity_estimation_50"
PRICE_SOURCES = ("live", "fixture")

FIXTURE_FUNDAMENTALS_NOTE = (
    "Exposures come from fixture fundamentals (tradingagents/factor_intelligence/"
    "fixtures.py), not live vendor data."
)
PSD_REPAIR_NOTE = (
    "negative eigenvalues of the stored factor covariance clipped to zero; "
    "§23 checks run on the matrix as estimated"
)


def risk_model_parameters(
    price_source: str,
    *,
    thresholds: ValidationThresholds = DEFAULT_THRESHOLDS,
) -> dict[str, Any]:
    """Everything that shapes a risk version's numbers, as recorded on it."""
    if price_source not in PRICE_SOURCES:
        raise ValueError(f"price_source must be one of {PRICE_SOURCES}, got {price_source!r}")
    params: dict[str, Any] = {
        "batch": 2,
        "history_length_days": DEFAULT_WINDOW,
        "min_history_days": default_min_history(DEFAULT_WINDOW),
        "live_universe_share": LIVE_UNIVERSE_SHARE,
    }
    params.update(estimation_parameters())
    params.update(covariance_parameters())
    params.update(specific_risk_parameters())
    params.update(backtest_parameters())
    params.update(
        {
            # Batch 1 exposures neutralize these factors (factor -> against).
            "exposure_neutralize": dict(NEUTRALIZE),
            "covariance_psd_repair": PSD_REPAIR_NOTE,
            "validation_thresholds": thresholds.as_dict(),
            "reconciliation_tolerance": RECONCILIATION_TOLERANCE,
            "universe": list(ESTIMATION_UNIVERSE),
            "price_source": price_source,
            "illustrative": price_source == "fixture",
            "fixed_fundamentals_disclosure": FIXED_EXPOSURES_DISCLOSURE,
            "fundamentals_source": FIXTURE_FUNDAMENTALS_NOTE,
        }
    )
    return json_safe(params)


def parameters_hash(parameters: dict[str, Any]) -> str:
    """sha256 of the parameters as canonical JSON."""
    canonical = json.dumps(parameters, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def risk_model_version_id(effective_date: str, price_source: str) -> str:
    """The id of the risk version for ``effective_date`` and ``price_source``
    under the current parameters."""
    return _version_id(effective_date, price_source, risk_model_parameters(price_source))


def _version_id(effective_date: str, price_source: str, parameters: dict[str, Any]) -> str:
    return _stable_id(
        "fmver",
        RISK_MODEL_NAME,
        RISK_METHODOLOGY_VERSION,
        effective_date,
        price_source,
        parameters_hash(parameters),
    )


def new_risk_model_version(
    effective_date: str,
    price_source: str,
    *,
    data_cutoff: str | None = None,
) -> FactorModelVersion:
    """A BUILDING risk version (not yet stored)."""
    params = risk_model_parameters(price_source)
    return FactorModelVersion(
        id=_version_id(effective_date, price_source, params),
        name=RISK_MODEL_NAME,
        version=RISK_MODEL_VERSION,
        universe=RISK_UNIVERSE,
        effective_date=effective_date,
        methodology_version=RISK_METHODOLOGY_VERSION,
        data_cutoff=data_cutoff or effective_date,
        factor_definitions=default_factor_definitions(),
        estimation_parameters=params,
        status=ModelStatus.BUILDING,
    )


def is_risk_model(model: FactorModelVersion) -> bool:
    return model.name == RISK_MODEL_NAME


# --------------------------------------------------------------------------
# PSD


@dataclass(frozen=True)
class PsdRepair:
    min_eigenvalue_before: float
    repaired: bool
    clipped_eigenvalues: int


def make_psd(matrix: np.ndarray) -> tuple[np.ndarray, PsdRepair]:
    """``matrix`` symmetrized, with negative eigenvalues clipped to zero."""
    C = np.asarray(matrix, dtype=float)
    C = 0.5 * (C + C.T)
    eigvals, eigvecs = np.linalg.eigh(C)
    lam_min = float(eigvals.min())
    negative = int(np.count_nonzero(eigvals < 0))
    if negative == 0:
        return C, PsdRepair(lam_min, False, 0)
    fixed = (eigvecs * np.clip(eigvals, 0.0, None)) @ eigvecs.T
    fixed = 0.5 * (fixed + fixed.T)
    return fixed, PsdRepair(lam_min, True, negative)


# --------------------------------------------------------------------------
# Estimation


@dataclass(frozen=True)
class RiskModelEstimate:
    """One run of §9-§11 on a price history, ready to store."""

    history: PriceHistory
    universe: UniverseExposures
    factor_returns: FactorReturnEstimate
    covariance: FactorCovarianceEstimate
    specific: SpecificRiskEstimate
    covariance_matrix: np.ndarray  # stored: annualized, shrunk, PSD
    psd_repair: PsdRepair

    @property
    def data_cutoff(self) -> str:
        return self.factor_returns.dates[-1] if self.factor_returns.dates else self.history.as_of

    # Rows as the repository stores them (strict JSON: no NaN or inf).

    def factor_return_rows(self) -> list[dict[str, Any]]:
        est = self.factor_returns
        codes = list(est.factor_codes or ())
        skipped = {d.index: d.reason for d in est.skipped_days}
        rows = []
        for t, day in enumerate(est.dates or ()):
            rows.append(
                json_safe(
                    {
                        "date": day,
                        "factor_returns": dict(zip(codes, est.factor_returns[t], strict=True)),
                        "standard_errors": dict(zip(codes, est.standard_errors[t], strict=True)),
                        "t_statistics": dict(zip(codes, est.t_statistics[t], strict=True)),
                        "observation_count": est.observation_count[t],
                        "r_squared": est.r_squared[t],
                        "condition_number": est.condition_number[t],
                        "clipped_count": est.clipped_count[t],
                        "skipped": t in skipped,
                        "skip_reason": skipped.get(t),
                    }
                )
            )
        return rows

    def covariance_record(self) -> dict[str, Any]:
        cov = self.covariance
        vols = np.sqrt(np.clip(np.diag(self.covariance_matrix), 0.0, None))
        return json_safe(
            {
                "factor_codes": list(cov.factor_codes),
                "matrix": self.covariance_matrix,
                "volatilities": dict(zip(cov.factor_codes, vols, strict=True)),
                "observation_count": cov.observation_count,
                "effective_observations": cov.effective_observations,
                "first_date": cov.first_date,
                "last_date": cov.last_date,
                "excluded_factors": [
                    {"code": e.code, "reason": e.reason} for e in cov.excluded_factors
                ],
                "dropped_days": [
                    {"date": d.date, "reason": d.reason} for d in cov.dropped_days
                ],
                "psd_repair": {
                    "min_eigenvalue_before": self.psd_repair.min_eigenvalue_before,
                    "repaired": self.psd_repair.repaired,
                    "clipped_eigenvalues": self.psd_repair.clipped_eigenvalues,
                },
                "parameters": cov.parameters,
            }
        )

    def specific_risk_rows(self) -> list[dict[str, Any]]:
        return [
            json_safe(
                {
                    "symbol": s.symbol,
                    "sector": s.sector,
                    "status": s.status,
                    "observation_count": s.observation_count,
                    "confidence": s.confidence,
                    "ewma_variance": s.ewma_variance,
                    "shrinkage_target": s.shrinkage_target,
                    "shrinkage_target_source": s.shrinkage_target_source,
                    "specific_variance": s.specific_variance,
                    "specific_volatility": s.specific_volatility,
                    "reason": s.reason,
                }
            )
            for s in self.specific.securities
        ]

    def residual_rows(self) -> list[dict[str, Any]]:
        est = self.factor_returns
        dates = list(est.dates or ())
        rows = []
        for j, symbol in enumerate(est.symbols or ()):
            resid = est.residuals[:, j]
            rows.append(
                json_safe(
                    {
                        "symbol": symbol,
                        "observation_count": int(np.isfinite(resid).sum()),
                        "dates": dates,
                        "residuals": resid,
                        "leverage": est.leverage[:, j],
                    }
                )
            )
        return rows


def estimate_risk_model(history: PriceHistory, *, as_of: str) -> RiskModelEstimate:
    """§9 factor returns, §10 covariance and §11 specific risk on ``history``,
    with exposures from today's (fixture) fundamentals held fixed."""
    universe = fixture_universe_exposures(as_of=as_of)
    factor_returns = estimate_universe_factor_returns(history.returns, universe)
    covariance = estimate_factor_covariance(factor_returns.factor_returns_frame())
    specific = estimate_universe_specific_risk(factor_returns, universe)
    matrix, repair = make_psd(covariance.matrix)
    return RiskModelEstimate(
        history=history,
        universe=universe,
        factor_returns=factor_returns,
        covariance=covariance,
        specific=specific,
        covariance_matrix=matrix,
        psd_repair=repair,
    )


def validate_estimate(
    estimate: RiskModelEstimate, thresholds: ValidationThresholds = DEFAULT_THRESHOLDS
) -> ValidationReport:
    """The §23 report of an estimate (run on the covariance as estimated)."""
    return validate_risk_model(
        estimate.factor_returns, estimate.covariance, estimate.specific, thresholds
    )


def backtest_estimate(estimate: RiskModelEstimate) -> dict[str, Any]:
    """The §29 realized-vs-predicted report of an estimate (strict JSON), on
    the universe's own returns over the version's window, with the stored
    (PSD) covariance and the estimated specific variances.

    Informational: it never raises. A backtest that fails to run is reported
    with its error, and the version's activation does not depend on it.
    """
    try:
        universe = estimate.universe
        cov = estimate.covariance
        codes = list(cov.factor_codes)
        returns = estimate.history.returns.reindex(columns=list(universe.symbols))
        returns.index = list(estimate.factor_returns.dates or returns.index)
        specific = pd.Series(
            {
                s.symbol: s.specific_variance
                for s in estimate.specific.securities
                if s.status == "estimated" and s.specific_variance is not None
            },
            dtype=float,
        )
        return backtest_report(
            exposures=universe.frame(),
            market_caps=pd.Series(universe.market_caps, index=list(universe.symbols)),
            factor_covariance=pd.DataFrame(estimate.covariance_matrix, index=codes, columns=codes),
            specific_variances=specific,
            returns=returns,
            half_life=float(cov.parameters["covariance_half_life_days"]),
            annualization=int(cov.parameters["annualization"]),
        )
    except Exception as exc:  # informational: a failure never blocks a version
        return backtest_error_report(exc)


def estimation_error_report(error: Exception) -> ValidationReport:
    """A failing report for an estimation that raised before §23 could run."""
    return ValidationReport(
        (
            ValidationCheck(
                group="estimation",
                name="estimation.completed",
                value=math.nan,
                threshold=None,
                comparison="reported",
                passed=False,
                detail=f"{type(error).__name__}: {error}",
            ),
        )
    )


# --------------------------------------------------------------------------
# Stored versions, read back


def _floats(values) -> list[float]:
    return [math.nan if v is None else float(v) for v in values]


@dataclass(frozen=True)
class StoredRiskModel:
    """A stored risk version and its estimates, as numbers again (None -> NaN)."""

    version: FactorModelVersion
    factor_returns: pd.DataFrame  # dates x factor codes, daily
    diagnostics: pd.DataFrame  # dates x (observation_count, r_squared, ...)
    covariance: pd.DataFrame  # factor codes x factor codes, annualized, PSD
    covariance_record: dict[str, Any]
    specific_risk: pd.DataFrame  # symbol-indexed, annualized
    validation_report: dict[str, Any] | None

    @property
    def price_source(self) -> str:
        return self.version.estimation_parameters["price_source"]

    @property
    def illustrative(self) -> bool:
        return bool(self.version.estimation_parameters["illustrative"])

    @classmethod
    def from_records(
        cls,
        version: FactorModelVersion,
        *,
        factor_returns: list[dict[str, Any]],
        covariance: dict[str, Any] | None,
        specific_risk: list[dict[str, Any]],
        validation_report: dict[str, Any] | None,
    ) -> StoredRiskModel:
        codes = [f.code for f in version.factor_definitions]
        dates = [d["date"] for d in factor_returns]
        fr = pd.DataFrame(
            [_floats(d["factor_returns"].get(c) for c in codes) for d in factor_returns],
            index=dates,
            columns=codes,
            dtype=float,
        )
        diag_cols = ("observation_count", "r_squared", "condition_number", "clipped_count")
        diagnostics = pd.DataFrame(
            {c: _floats(d[c] for d in factor_returns) for c in diag_cols}, index=dates
        )
        diagnostics["skipped"] = [bool(d["skipped"]) for d in factor_returns]
        diagnostics["skip_reason"] = [d["skip_reason"] for d in factor_returns]
        if covariance is None:
            cov = pd.DataFrame(dtype=float)
            covariance = {}
        else:
            cov_codes = list(covariance["factor_codes"])
            cov = pd.DataFrame(
                [_floats(row) for row in covariance["matrix"]],
                index=cov_codes,
                columns=cov_codes,
            )
        spec = pd.DataFrame(specific_risk)
        if not spec.empty:
            spec = spec.set_index("symbol")
        return cls(
            version=version,
            factor_returns=fr,
            diagnostics=diagnostics,
            covariance=cov,
            covariance_record=covariance,
            specific_risk=spec,
            validation_report=validation_report,
        )


def residuals_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """dates x symbols residuals from stored residual rows (NaN where none)."""
    if not rows:
        return pd.DataFrame(dtype=float)
    return pd.DataFrame(
        {r["symbol"]: _floats(r["residuals"]) for r in rows}, index=rows[0]["dates"]
    )
