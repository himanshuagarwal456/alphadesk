"""Realized vs predicted volatility (§29 backtests): the pure function and the
report a risk version stores. Pure numpy; no network, no database."""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from tradingagents.factor_intelligence.backtest import (
    BACKTEST_BAND,
    CAP_WEIGHTED_UNIVERSE,
    EQUAL_WEIGHTED_UNIVERSE,
    TOP_NAMES_EQUAL_WEIGHTED,
    backtest_error_report,
    backtest_report,
    realized_vs_predicted,
)
from tradingagents.factor_intelligence.covariance import (
    DEFAULT_COVARIANCE_HALF_LIFE,
    estimate_factor_covariance,
)


def _planted_book(days: int = 504, names: int = 6, seed: int = 11):
    """Holdings driven by two correlated factors plus specific noise, and the
    true model they were planted from (annualized)."""
    rng = np.random.default_rng(seed)
    daily = np.array([0.21, 0.24]) / math.sqrt(252)
    F_daily = np.outer(daily, daily) * np.array([[1.0, 0.9], [0.9, 1.0]])
    f = rng.standard_normal((days, 2)) @ np.linalg.cholesky(F_daily).T
    X = rng.normal(0.0, 1.0, (names, 2))
    spec_daily = rng.uniform(0.005, 0.015, names)
    returns = f @ X.T + rng.standard_normal((days, names)) * spec_daily
    return returns, X, F_daily * 252, spec_daily**2 * 252, f


def test_predicted_is_the_factor_model_volatility_of_the_book() -> None:
    returns, X, F, d, _ = _planted_book()
    w = np.array([0.3, -0.2, 0.25, 0.1, 0.15, 0.2])
    got = realized_vs_predicted(w, X, F, d, returns)
    b = X.T @ w
    assert got.predicted_volatility == pytest.approx(math.sqrt(b @ F @ b + np.sum(w**2 * d)))


def test_realized_is_measured_like_the_factor_covariance() -> None:
    """EWMA realized variance of the book is wᵀ S w, S the unshrunk EWMA
    covariance of the holdings (same half-life, weights, demeaning and
    denominator); the full-window one is the plain sample variance."""
    returns, X, F, d, _ = _planted_book()
    w = np.array([0.3, -0.2, 0.25, 0.1, 0.15, 0.2])
    got = realized_vs_predicted(w, X, F, d, returns)
    S = estimate_factor_covariance(returns, shrinkage=0.0).sample_matrix
    assert got.realized_volatility_ewma == pytest.approx(math.sqrt(w @ S @ w), rel=1e-12)
    assert got.realized_volatility_full == pytest.approx(
        np.std(returns @ w, ddof=1) * math.sqrt(252), rel=1e-12
    )
    assert got.half_life_days == DEFAULT_COVARIANCE_HALF_LIFE == 90
    assert got.days_used == 504
    assert got.ratio == pytest.approx(got.predicted_volatility / got.realized_volatility_ewma)
    assert got.full_window_ratio == pytest.approx(
        got.predicted_volatility / got.realized_volatility_full
    )


def test_a_true_model_predicts_within_the_band() -> None:
    returns, X, F, d, _ = _planted_book()
    got = realized_vs_predicted(np.full(6, 1 / 6), X, F, d, returns)
    assert BACKTEST_BAND == (0.85, 1.15)
    assert got.within()
    # Twice the true variance misses it.
    assert not realized_vs_predicted(np.full(6, 1 / 6), X, 2 * F, 2 * d, returns).within()


def test_a_book_hedged_across_correlated_factors_predicts_near_realized() -> None:
    """The planted 0.9 pair at live-sized vols, a book short one and long the
    other: the estimated covariance (equal-weighted target) predicts within
    15% of realized EWMA-90 vol; the old own-diagonal target does not."""
    rng = np.random.default_rng(5)
    daily = np.array([0.21, 0.24]) / math.sqrt(252)
    cov = np.outer(daily, daily) * np.array([[1.0, 0.9], [0.9, 1.0]])
    f = rng.standard_normal((504, 2)) @ np.linalg.cholesky(cov).T
    X = np.array([[-1.25, 1.17]])  # one holding carrying the book's exposures
    est = estimate_factor_covariance(f)
    S = est.sample_matrix
    old = 0.9 * S + 0.1 * np.diag(np.diag(S))
    ret = f @ X.T
    new_fit = realized_vs_predicted([1.0], X, est.matrix, [0.0], ret)
    old_fit = realized_vs_predicted([1.0], X, old, [0.0], ret)
    assert new_fit.within()
    assert old_fit.ratio > 1.15


def test_only_days_when_every_holding_has_a_return_count() -> None:
    returns, X, F, d, _ = _planted_book(days=200)
    returns[:30, 2] = np.nan  # a later listing
    returns[100, 4] = np.nan  # one missing day
    dates = [d_.strftime("%Y-%m-%d") for d_ in pd.bdate_range("2026-01-01", periods=200)]
    frame = pd.DataFrame(returns, index=pd.to_datetime(dates))
    w = np.full(6, 1 / 6)
    got = realized_vs_predicted(w, X, F, d, frame)
    assert got.days_used == 200 - 31
    assert got.first_date == dates[30] and got.last_date == dates[-1]
    # EWMA ages still count back from the window's last day.
    ok = np.isfinite(returns).all(axis=1)
    book = returns[ok] @ w
    age = np.arange(199, -1, -1)[ok]
    wt = 0.5 ** (age / 90)
    mean = wt @ book / wt.sum()
    var = wt @ (book - mean) ** 2 / (wt.sum() - (wt**2).sum() / wt.sum())
    assert got.realized_volatility_ewma == pytest.approx(math.sqrt(var * 252), rel=1e-12)


def test_bad_inputs_are_refused() -> None:
    returns, X, F, d, _ = _planted_book(days=50)
    w = np.full(6, 1 / 6)
    with pytest.raises(ValueError, match="returns"):
        realized_vs_predicted(w, X, F, d, returns[:, :5])
    with pytest.raises(ValueError, match="exposures"):
        realized_vs_predicted(w, X[:, :1], F, d, returns)
    with pytest.raises(ValueError, match="specific"):
        realized_vs_predicted(w, X, F, d[:5], returns)
    with pytest.raises(ValueError, match="finite"):
        realized_vs_predicted([math.nan, *w[1:]], X, F, d, returns)
    one_day = returns.copy()
    one_day[1:, 0] = np.nan
    with pytest.raises(ValueError, match="at least 2"):
        realized_vs_predicted(w, X, F, d, one_day)


# --------------------------------------------------------------------------
# The stored report


def _universe(names: int = 30, days: int = 504, seed: int = 3):
    returns, X, F, d, _ = _planted_book(days=days, names=names, seed=seed)
    symbols = [f"S{k:02d}" for k in range(names)]
    codes = ["A", "B"]
    caps = pd.Series(np.linspace(1e10, 3e11, names), index=symbols)
    return {
        "exposures": pd.DataFrame(X, index=symbols, columns=codes),
        "market_caps": caps,
        "factor_covariance": pd.DataFrame(F, index=codes, columns=codes),
        "specific_variances": pd.Series(d, index=symbols),
        "returns": pd.DataFrame(
            returns,
            index=[t.strftime("%Y-%m-%d") for t in pd.bdate_range("2024-12-02", periods=days)],
            columns=symbols,
        ),
    }


def test_the_report_has_the_three_universe_books_with_pass_flags() -> None:
    inputs = _universe()
    report = backtest_report(**inputs)
    json.dumps(report, allow_nan=False)
    assert report["informational"] is True
    assert report["band"] == [0.85, 1.15]
    assert report["half_life_days"] == 90
    books = {b["book"]: b for b in report["books"]}
    assert list(books) == [CAP_WEIGHTED_UNIVERSE, EQUAL_WEIGHTED_UNIVERSE, TOP_NAMES_EQUAL_WEIGHTED]
    assert books[CAP_WEIGHTED_UNIVERSE]["names"] == 30
    assert books[EQUAL_WEIGHTED_UNIVERSE]["names"] == 30
    assert books[TOP_NAMES_EQUAL_WEIGHTED]["names"] == 10
    for b in books.values():
        assert b["pass"] is (0.85 <= b["ratio"] <= 1.15)
        assert b["days_used"] == 504
        assert b["first_date"] == "2024-12-02"
    assert report["pass"] is all(b["pass"] for b in books.values())
    assert report["pass"] is True  # the true model

    # The books are the ones named: the ten largest, equal-weighted, and the
    # cap-weighted universe.
    caps = inputs["market_caps"]
    top = list(caps.sort_values(ascending=False).index[:10])
    want = realized_vs_predicted(
        np.full(10, 0.1),
        inputs["exposures"].loc[top].to_numpy(),
        inputs["factor_covariance"].to_numpy(),
        inputs["specific_variances"][top].to_numpy(),
        inputs["returns"][top],
    )
    assert books[TOP_NAMES_EQUAL_WEIGHTED]["ratio"] == pytest.approx(want.ratio, rel=1e-12)
    cw = (caps / caps.sum()).to_numpy()
    want = realized_vs_predicted(
        cw,
        inputs["exposures"].to_numpy(),
        inputs["factor_covariance"].to_numpy(),
        inputs["specific_variances"].to_numpy(),
        inputs["returns"],
    )
    assert books[CAP_WEIGHTED_UNIVERSE]["predicted_volatility"] == pytest.approx(
        want.predicted_volatility, rel=1e-12
    )


def test_a_miss_is_flagged_not_raised() -> None:
    inputs = _universe()
    inputs["factor_covariance"] = inputs["factor_covariance"] * 4
    inputs["specific_variances"] = inputs["specific_variances"] * 4
    report = backtest_report(**inputs)
    assert report["pass"] is False
    assert all(b["ratio"] > 1.15 and b["pass"] is False for b in report["books"])


def test_names_without_specific_risk_or_caps_are_left_out_of_books() -> None:
    inputs = _universe()
    inputs["specific_variances"].iloc[0] = math.nan  # no estimate
    inputs["market_caps"].iloc[1] = math.nan  # no cap: not cap-weighted, not top 10
    report = backtest_report(**inputs)
    books = {b["book"]: b for b in report["books"]}
    assert books[EQUAL_WEIGHTED_UNIVERSE]["names"] == 29
    assert books[CAP_WEIGHTED_UNIVERSE]["names"] == 28

    inputs["market_caps"][:] = math.nan
    books = {b["book"]: b for b in backtest_report(**inputs)["books"]}
    assert books[CAP_WEIGHTED_UNIVERSE] == {
        "book": CAP_WEIGHTED_UNIVERSE,
        "description": books[CAP_WEIGHTED_UNIVERSE]["description"],
        "names": 0,
        "pass": False,
        "detail": "no name to weight",
    }
    assert books[EQUAL_WEIGHTED_UNIVERSE]["ratio"] is not None


def test_an_error_report_fails_informationally() -> None:
    report = backtest_error_report(RuntimeError("boom"))
    assert report["pass"] is False and report["informational"] is True
    assert report["books"] == [] and report["error"] == "RuntimeError: boom"
    json.dumps(report, allow_nan=False)
