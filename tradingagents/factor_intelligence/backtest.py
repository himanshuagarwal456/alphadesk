"""Realized versus predicted volatility (§29 backtests, Batch 2).

``realized_vs_predicted`` is pure numpy: it takes a book's weights, its
holdings' factor exposures, the (annualized) factor covariance, the holdings'
(annualized) specific variances and the holdings' daily returns, and returns
the book's predicted volatility next to its realized volatility on those
returns.

- Predicted: sqrt(wᵀ (X F Xᵀ + D) w), as in ``risk_decomposition``.
- Realized, EWMA: the book's daily returns ``r_t = Σ wᵢ rᵢ,t`` weighted
  0.5 ** (age / half_life), age counted in trading days back from the window's
  last day, demeaned with the weighted mean and divided by the reliability
  denominator Σw - Σw²/Σw, annualized ×252. This is how the factor covariance
  (§10) is estimated, with the covariance half-life (90 days), so the two are
  measured alike.
- Realized, full window: the plain sample volatility (n - 1) of the same days.
- A day counts only when every holding has a return; ``days_used`` says how
  many did.
- ``ratio`` is predicted / realized EWMA, ``full_window_ratio`` predicted /
  realized over the full window.

``backtest_report`` runs it at version build on three universe books (the
cap-weighted universe, the equal-weighted universe and the ten largest names
equal-weighted) and flags each ratio against 0.85-1.15. The report is
informational: it is stored with the §23 report but never decides whether a
version activates, so a market regime the model has not caught up with
cannot take the risk view down.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from tradingagents.factor_intelligence.covariance import (
    ANNUALIZATION,
    DEFAULT_COVARIANCE_HALF_LIFE,
    ewma_weights,
)
from tradingagents.factor_intelligence.validation import json_safe

BACKTEST_BAND = (0.85, 1.15)
TOP_NAMES = 10
CAP_WEIGHTED_UNIVERSE = "cap_weighted_universe"
EQUAL_WEIGHTED_UNIVERSE = "equal_weighted_universe"
TOP_NAMES_EQUAL_WEIGHTED = "top_10_equal_weighted"
BACKTEST_BOOKS: dict[str, str] = {
    CAP_WEIGHTED_UNIVERSE: "the estimation universe, weighted by market cap",
    EQUAL_WEIGHTED_UNIVERSE: "the estimation universe, equal-weighted",
    TOP_NAMES_EQUAL_WEIGHTED: f"the {TOP_NAMES} largest names by market cap, equal-weighted",
}
BACKTEST_NOTE = (
    "Informational: predicted volatility over realized volatility of the same "
    "weights on the model's own window, EWMA at the covariance half-life. A "
    "ratio outside the band does not stop the version from activating."
)


@dataclass(frozen=True)
class RealizedVsPredicted:
    """A book's predicted volatility next to its realized volatility (annualized)."""

    predicted_volatility: float
    realized_volatility_ewma: float
    realized_volatility_full: float
    half_life_days: float
    days_used: int
    first_date: str | None
    last_date: str | None

    @property
    def ratio(self) -> float:
        """Predicted / realized EWMA volatility (NaN when realized is zero)."""
        return _ratio(self.predicted_volatility, self.realized_volatility_ewma)

    @property
    def full_window_ratio(self) -> float:
        return _ratio(self.predicted_volatility, self.realized_volatility_full)

    def within(self, band: tuple[float, float] = BACKTEST_BAND) -> bool:
        r = self.ratio
        return bool(math.isfinite(r) and band[0] <= r <= band[1])


def _ratio(num: float, den: float) -> float:
    return float(num / den) if den > 0 and math.isfinite(den) else math.nan


def realized_vs_predicted(
    weights: Sequence[float] | np.ndarray,
    exposures: np.ndarray | pd.DataFrame,
    factor_covariance: np.ndarray | pd.DataFrame,
    specific_variances: Sequence[float] | np.ndarray,
    returns: np.ndarray | pd.DataFrame,
    *,
    half_life: float = DEFAULT_COVARIANCE_HALF_LIFE,
    annualization: int = ANNUALIZATION,
    dates: Sequence | None = None,
) -> RealizedVsPredicted:
    """Predicted and realized volatility of one book.

    ``weights`` (n holdings), ``exposures`` (n x k), ``factor_covariance``
    (k x k, annualized), ``specific_variances`` (n, annualized) and
    ``returns`` (days x n daily simple returns, oldest first, NaN where a
    holding has none). A DataFrame of returns supplies its own dates. Raises
    ``ValueError`` on mismatched shapes or fewer than 2 days on which every
    holding has a return.
    """
    w = np.asarray(weights, dtype=float).reshape(-1)
    n = w.shape[0]
    X = np.asarray(exposures, dtype=float).reshape(n, -1) if n else np.zeros((0, 0))
    F = np.asarray(factor_covariance, dtype=float)
    d = np.asarray(specific_variances, dtype=float).reshape(-1)
    if isinstance(returns, pd.DataFrame):
        if dates is None:
            index = returns.index
            if isinstance(index, pd.DatetimeIndex):
                dates = [t.strftime("%Y-%m-%d") for t in index]
            else:
                dates = [str(t) for t in index]
        R = returns.to_numpy(dtype=float)
    else:
        R = np.asarray(returns, dtype=float)
    if R.ndim != 2 or R.shape[1] != n:
        raise ValueError(f"returns must be days x {n} holdings, got shape {R.shape}")
    if X.shape != (n, F.shape[0]) or F.shape[0] != F.shape[1]:
        raise ValueError(
            f"exposures {X.shape} and factor covariance {F.shape} do not match {n} holdings"
        )
    if d.shape != (n,):
        raise ValueError(f"{d.shape[0]} specific variances for {n} holdings")
    if dates is not None and len(dates) != R.shape[0]:
        raise ValueError(f"dates has {len(dates)} labels for {R.shape[0]} days")
    if not (np.isfinite(w).all() and np.isfinite(X).all() and np.isfinite(d).all()):
        raise ValueError("weights, exposures and specific variances must be finite")

    b = X.T @ w
    predicted = math.sqrt(max(float(b @ F @ b + np.sum(w**2 * d)), 0.0))

    rows = np.flatnonzero(np.isfinite(R).all(axis=1))
    if rows.size < 2:
        raise ValueError(
            f"{rows.size} day(s) on which every holding has a return; at least 2 needed"
        )
    book = R[rows] @ w
    age_weights = ewma_weights(R.shape[0], half_life)[rows]
    sw = age_weights.sum()
    mean = age_weights @ book / sw
    denom = sw - np.sum(age_weights**2) / sw
    ewma_var = float(age_weights @ (book - mean) ** 2 / denom)
    full_var = float(np.var(book, ddof=1))
    return RealizedVsPredicted(
        predicted_volatility=predicted,
        realized_volatility_ewma=math.sqrt(max(ewma_var, 0.0) * annualization),
        realized_volatility_full=math.sqrt(max(full_var, 0.0) * annualization),
        half_life_days=float(half_life),
        days_used=int(rows.size),
        first_date=None if dates is None else str(dates[rows[0]]),
        last_date=None if dates is None else str(dates[rows[-1]]),
    )


def backtest_parameters() -> dict[str, Any]:
    """What shapes the stored backtest, as recorded on a risk version."""
    return {
        "backtest_band": list(BACKTEST_BAND),
        "backtest_books": list(BACKTEST_BOOKS),
    }


def _book_weights(symbols: list[str], caps: np.ndarray) -> dict[str, dict[str, float]]:
    """The three universe books over ``symbols`` (caps aligned; NaN unknown)."""
    usable = np.isfinite(caps) & (caps > 0)
    books: dict[str, dict[str, float]] = {}
    if usable.any():
        total = caps[usable].sum()
        books[CAP_WEIGHTED_UNIVERSE] = {
            s: float(c / total) for s, c, ok in zip(symbols, caps, usable, strict=True) if ok
        }
    if symbols:
        books[EQUAL_WEIGHTED_UNIVERSE] = dict.fromkeys(symbols, 1.0 / len(symbols))
    if usable.any():
        order = np.argsort(np.where(usable, caps, -np.inf))[::-1]
        top = [symbols[i] for i in order[:TOP_NAMES] if usable[i]]
        books[TOP_NAMES_EQUAL_WEIGHTED] = dict.fromkeys(top, 1.0 / len(top))
    return books


def backtest_report(
    *,
    exposures: pd.DataFrame,
    market_caps: pd.Series,
    factor_covariance: pd.DataFrame,
    specific_variances: pd.Series,
    returns: pd.DataFrame,
    half_life: float = DEFAULT_COVARIANCE_HALF_LIFE,
    annualization: int = ANNUALIZATION,
    band: tuple[float, float] = BACKTEST_BAND,
) -> dict[str, Any]:
    """The stored §29 report: each universe book's predicted / realized
    volatility, flagged against ``band``. Strict JSON (no NaN).

    ``exposures`` (symbols x factor codes; reindexed to the covariance's
    codes), ``market_caps`` and ``specific_variances`` (annualized) are by
    symbol, ``returns`` dates x symbols. The books are made of the names that
    have a specific variance and exposures. A book that cannot be measured is
    listed with ``pass`` false and its reason.
    """
    codes = [str(c) for c in factor_covariance.columns]
    F = factor_covariance.loc[codes, codes].to_numpy(dtype=float)
    spec = specific_variances[np.isfinite(specific_variances.astype(float))]
    symbols = [s for s in exposures.index if s in spec.index and s in returns.columns]
    caps = market_caps.reindex(symbols).to_numpy(dtype=float)
    X_all = exposures.reindex(index=symbols, columns=codes).fillna(0.0)

    books = []
    for name, description in BACKTEST_BOOKS.items():
        weights = _book_weights(symbols, caps).get(name)
        entry: dict[str, Any] = {"book": name, "description": description}
        if not weights:
            entry.update({"names": 0, "pass": False, "detail": "no name to weight"})
            books.append(entry)
            continue
        names = list(weights)
        try:
            result = realized_vs_predicted(
                [weights[s] for s in names],
                X_all.loc[names].to_numpy(dtype=float),
                F,
                spec.reindex(names).to_numpy(dtype=float),
                returns.reindex(columns=names),
                half_life=half_life,
                annualization=annualization,
            )
        except ValueError as exc:
            entry.update({"names": len(names), "pass": False, "detail": str(exc)})
            books.append(entry)
            continue
        entry.update(
            {
                "names": len(names),
                "predicted_volatility": result.predicted_volatility,
                "realized_volatility_ewma": result.realized_volatility_ewma,
                "realized_volatility_full": result.realized_volatility_full,
                "days_used": result.days_used,
                "first_date": result.first_date,
                "last_date": result.last_date,
                "ratio": result.ratio,
                "full_window_ratio": result.full_window_ratio,
                "pass": result.within(band),
                "detail": None,
            }
        )
        books.append(entry)
    return json_safe(
        {
            "pass": all(b["pass"] for b in books),
            "informational": True,
            "band": list(band),
            "half_life_days": float(half_life),
            "note": BACKTEST_NOTE,
            "books": books,
            "error": None,
        }
    )


def backtest_error_report(error: Exception, band: tuple[float, float] = BACKTEST_BAND) -> dict:
    """The stored report when the backtest itself raised: no ratios, ``pass``
    false, and the error. The version still activates on its §23 report."""
    return {
        "pass": False,
        "informational": True,
        "band": list(band),
        "half_life_days": None,
        "note": BACKTEST_NOTE,
        "books": [],
        "error": f"{type(error).__name__}: {error}",
    }
