"""Risk-model validation (§23, Batch 2): regression, covariance and specific
risk checks.

Each check reports its name, the value measured, the threshold it is held
to, and whether it passed. A report passes when every check does; slice 4
records the thresholds on the model version and blocks activation of a
version whose report fails.

Regression (over the days that were estimated):
- ``regression.mean_observation_count`` >= 40
- ``regression.max_condition_number`` <= 1e4 (of XᵀWX)
- ``regression.mean_r_squared``: reported, no threshold (always passes)
- ``regression.factor_return_stability``: share of days with any |t| > 10,
  <= 5%

Covariance (the annualized, shrunk matrix):
- ``covariance.symmetric``: max |C - Cᵀ| <= 1e-12
- ``covariance.min_eigenvalue`` >= -1e-10 (positive semidefinite)
- ``covariance.positive_diagonal``: smallest variance > 0
- ``covariance.condition_number`` <= 1e6 (λmax / λmin; infinite when
  λmin <= 0)
- ``covariance.factor_volatility``: every annualized vol in [0.1%, 100%]

Specific risk:
- ``specific_risk.volatility``: every estimated annualized specific vol in
  [1%, 200%]

A check with nothing to measure (no estimated day, no estimated security)
fails: its value is NaN.

A failing report can hold inf or NaN, which strict JSON has no words for:
store and serve ``ValidationReport.to_json_dict()``, where they are null.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

REPORTED = "reported"


@dataclass(frozen=True)
class ValidationThresholds:
    min_mean_observation_count: float = 40
    max_regression_condition_number: float = 1e4
    max_abs_t_statistic: float = 10.0
    max_unstable_day_share: float = 0.05
    symmetry_tolerance: float = 1e-12
    min_eigenvalue: float = -1e-10
    max_covariance_condition_number: float = 1e6
    min_factor_volatility: float = 0.001
    max_factor_volatility: float = 1.0
    min_specific_volatility: float = 0.01
    max_specific_volatility: float = 2.0

    def as_dict(self) -> dict[str, float]:
        """The thresholds as recorded on a model version."""
        return {k: float(v) for k, v in asdict(self).items()}


DEFAULT_THRESHOLDS = ValidationThresholds()


@dataclass(frozen=True)
class ValidationCheck:
    """One §23 check.

    ``comparison`` says how ``value`` meets ``threshold``: ">=", "<=", ">",
    "between" (threshold is [low, high] and value is [min, max] of the
    measured set), or "reported" (no threshold).
    """

    group: str  # "regression" | "covariance" | "specific_risk"
    name: str
    value: float | list[float]
    threshold: float | list[float] | None
    comparison: str
    passed: bool
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "name": self.name,
            "value": self.value,
            "threshold": self.threshold,
            "comparison": self.comparison,
            "pass": self.passed,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ValidationReport:
    checks: tuple[ValidationCheck, ...]

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def failed(self) -> tuple[ValidationCheck, ...]:
        return tuple(c for c in self.checks if not c.passed)

    def check(self, name: str) -> ValidationCheck:
        for c in self.checks:
            if c.name == name:
                return c
        raise KeyError(name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pass": self.passed,
            "failed": [c.name for c in self.failed],
            "checks": [c.to_dict() for c in self.checks],
        }

    def to_json_dict(self) -> dict[str, Any]:
        """``to_dict`` with every non-finite number (an infinite condition
        number, a NaN "nothing to check" value) as None, so the report can be
        stored and served as strict JSON. Use this to store or serve a report."""
        return json_safe(self.to_dict())

    def __add__(self, other: ValidationReport) -> ValidationReport:
        return ValidationReport(self.checks + other.checks)


def json_safe(value: Any) -> Any:
    """``value`` with every non-finite float (inf, -inf, NaN) replaced by None,
    through nested dicts, lists and tuples; numpy scalars become Python ones."""
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return value


def _num(x: float) -> float:
    return float(x)


def _at_least(group, name, value, threshold, detail=None) -> ValidationCheck:
    value = _num(value)
    return ValidationCheck(group, name, value, _num(threshold), ">=", value >= threshold, detail)


def _at_most(group, name, value, threshold, detail=None) -> ValidationCheck:
    value = _num(value)
    return ValidationCheck(group, name, value, _num(threshold), "<=", value <= threshold, detail)


def _between(group, name, values: np.ndarray, labels: Iterable[str], low, high) -> ValidationCheck:
    values = np.asarray(values, dtype=float)
    labels = list(labels)
    if values.size == 0:
        return ValidationCheck(
            group, name, [math.nan, math.nan], [low, high], "between", False, "nothing to check"
        )
    ok = np.isfinite(values) & (values >= low) & (values <= high)
    bad = [f"{lab}={val:.6g}" for lab, val, good in zip(labels, values, ok, strict=True) if not good]
    finite = values[np.isfinite(values)]
    lo_v = float(finite.min()) if finite.size else math.nan
    hi_v = float(finite.max()) if finite.size else math.nan
    return ValidationCheck(
        group,
        name,
        [lo_v, hi_v],
        [float(low), float(high)],
        "between",
        bool(ok.all()),
        f"outside: {', '.join(bad)}" if bad else None,
    )


# --------------------------------------------------------------------------


def regression_checks(
    estimate, thresholds: ValidationThresholds = DEFAULT_THRESHOLDS
) -> ValidationReport:
    """Checks on a ``FactorReturnEstimate`` (§9), over its estimated days."""
    g = "regression"
    days = estimate.estimated
    n_days = int(days.sum())
    skipped = f"{len(estimate.skipped_days)} day(s) skipped" if estimate.skipped_days else None
    if n_days == 0:
        nan = math.nan
        return ValidationReport(
            (
                _at_least(g, "regression.mean_observation_count", nan,
                          thresholds.min_mean_observation_count, "no estimated day"),
                _at_most(g, "regression.max_condition_number", nan,
                         thresholds.max_regression_condition_number, "no estimated day"),
                ValidationCheck(g, "regression.mean_r_squared", nan, None, REPORTED, True,
                                "no estimated day"),
                _at_most(g, "regression.factor_return_stability", nan,
                         thresholds.max_unstable_day_share, "no estimated day"),
            )
        )
    t = np.abs(estimate.t_statistics[days])
    with np.errstate(invalid="ignore"):
        unstable = np.nan_to_num(t, nan=0.0) > thresholds.max_abs_t_statistic
    unstable_days = int(unstable.any(axis=1).sum())
    detail = f"{unstable_days} of {n_days} days have a factor with |t| > " \
        f"{thresholds.max_abs_t_statistic:g}"
    if unstable_days and estimate.factor_codes is not None:
        per = unstable.sum(axis=0)
        detail += " (" + ", ".join(
            f"{c} {int(k)}" for c, k in zip(estimate.factor_codes, per, strict=True) if k
        ) + ")"
    r2 = estimate.r_squared[days]
    return ValidationReport(
        (
            _at_least(g, "regression.mean_observation_count",
                      float(np.mean(estimate.observation_count[days])),
                      thresholds.min_mean_observation_count,
                      f"{n_days} estimated day(s)" + (f"; {skipped}" if skipped else "")),
            _at_most(g, "regression.max_condition_number",
                     float(np.max(estimate.condition_number[days])),
                     thresholds.max_regression_condition_number),
            ValidationCheck(g, "regression.mean_r_squared",
                            float(np.nanmean(r2)) if np.isfinite(r2).any() else math.nan,
                            None, REPORTED, True),
            _at_most(g, "regression.factor_return_stability", unstable_days / n_days,
                     thresholds.max_unstable_day_share, detail),
        )
    )


def covariance_matrix_checks(
    matrix: np.ndarray,
    factor_codes: Iterable[str] | None = None,
    thresholds: ValidationThresholds = DEFAULT_THRESHOLDS,
) -> ValidationReport:
    """Checks on an annualized factor covariance matrix (§10)."""
    g = "covariance"
    C = np.asarray(matrix, dtype=float)
    if C.ndim != 2 or C.shape[0] != C.shape[1] or C.shape[0] == 0:
        raise ValueError(f"covariance must be a non-empty square matrix, got shape {C.shape}")
    codes = list(factor_codes) if factor_codes is not None else [f"F{k}" for k in range(len(C))]
    if len(codes) != len(C):
        raise ValueError(f"{len(codes)} factor codes for a {len(C)}x{len(C)} covariance")
    if not np.isfinite(C).all():
        asym = math.nan
        eig = np.array([math.nan])
    else:
        asym = float(np.max(np.abs(C - C.T)))
        eig = np.linalg.eigvalsh(0.5 * (C + C.T))
    lam_min, lam_max = float(eig.min()), float(eig.max())
    if not math.isfinite(lam_min):
        cond = math.nan
    elif lam_min <= 0:
        cond = math.inf
    else:
        cond = lam_max / lam_min
    diag = np.diag(C)
    min_diag = float(diag.min())
    with np.errstate(invalid="ignore"):
        vols = np.where(diag >= 0, np.sqrt(np.abs(diag)), np.nan)
    nonpositive = [c for c, d in zip(codes, diag, strict=True) if not d > 0]
    return ValidationReport(
        (
            _at_most(g, "covariance.symmetric", asym, thresholds.symmetry_tolerance,
                     "max |C - Cᵀ|"),
            _at_least(g, "covariance.min_eigenvalue", lam_min, thresholds.min_eigenvalue,
                      "positive semidefinite"),
            ValidationCheck(g, "covariance.positive_diagonal", min_diag, 0.0, ">",
                            bool(min_diag > 0),
                            f"not positive: {', '.join(nonpositive)}" if nonpositive else None),
            _at_most(g, "covariance.condition_number", cond,
                     thresholds.max_covariance_condition_number, "λmax / λmin"),
            _between(g, "covariance.factor_volatility", vols, codes,
                     thresholds.min_factor_volatility, thresholds.max_factor_volatility),
        )
    )


def covariance_checks(
    covariance, thresholds: ValidationThresholds = DEFAULT_THRESHOLDS
) -> ValidationReport:
    """Checks on a ``FactorCovarianceEstimate``."""
    return covariance_matrix_checks(covariance.matrix, covariance.factor_codes, thresholds)


def specific_risk_checks(
    specific, thresholds: ValidationThresholds = DEFAULT_THRESHOLDS
) -> ValidationReport:
    """Checks on a ``SpecificRiskEstimate``'s estimated securities (§11)."""
    est = specific.estimated
    return ValidationReport(
        (
            _between(
                "specific_risk",
                "specific_risk.volatility",
                np.array([s.specific_volatility for s in est], dtype=float),
                [s.symbol for s in est],
                thresholds.min_specific_volatility,
                thresholds.max_specific_volatility,
            ),
        )
    )


def validate_risk_model(
    factor_returns,
    covariance,
    specific,
    thresholds: ValidationThresholds = DEFAULT_THRESHOLDS,
) -> ValidationReport:
    """Every §23 check for one model: regression, covariance, specific risk."""
    return (
        regression_checks(factor_returns, thresholds)
        + covariance_checks(covariance, thresholds)
        + specific_risk_checks(specific, thresholds)
    )
