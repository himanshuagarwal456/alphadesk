"""Batch 2 (§14) portfolio risk decomposition tests."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from tradingagents.factor_intelligence.risk_decomposition import (
    RECONCILIATION_TOLERANCE,
    decompose_portfolio_risk,
    gross_coverage,
    holding_weights,
)

N_STYLES = 9  # market beta + 8 style factors, as in the Batch 1 catalog
N_SECTORS = 10
BOOK_KINDS = ("long-only", "long/short", "single name", "with cash")


def _random_model(rng: np.random.Generator, n: int):
    """A plausible annualized model: style + one-hot sector exposures, PSD covariance."""
    k = N_STYLES + N_SECTORS
    styles = rng.normal(0.0, 1.0, size=(n, N_STYLES))
    sectors = np.zeros((n, N_SECTORS))
    sectors[np.arange(n), rng.integers(0, N_SECTORS, size=n)] = 1.0
    X = np.hstack([styles, sectors])
    A = rng.normal(size=(k, k + 5))
    corr = A @ A.T
    corr /= np.sqrt(np.outer(np.diag(corr), np.diag(corr)))
    vols = rng.uniform(0.02, 0.30, size=k)
    F = corr * np.outer(vols, vols)
    F = (F + F.T) / 2.0
    d = rng.uniform(0.10, 0.60, size=n) ** 2
    return X, F, d


def _random_book(rng: np.random.Generator, kind: str):
    """Market values and cash for one book; weights are market value / NAV."""
    if kind == "single name":
        n = 1
        mv = rng.uniform(1e3, 1e6, size=1) * rng.choice([1.0, -1.0])
        cash = abs(mv[0]) * rng.uniform(0.0, 1.0) + (2 * abs(mv[0]) if mv[0] < 0 else 0.0)
    elif kind == "long-only":
        n = int(rng.integers(2, 60))
        mv = rng.lognormal(10.0, 1.0, size=n)
        cash = 0.0
    elif kind == "long/short":
        n = int(rng.integers(2, 60))
        mv = rng.lognormal(10.0, 1.0, size=n) * rng.choice([1.0, -1.0], size=n)
        mv[0], mv[-1] = abs(mv[0]), -abs(mv[-1])  # at least one long and one short
        # short proceeds sit in cash, so NAV stays positive
        cash = float(-mv[mv < 0].sum()) + rng.uniform(0.0, 1e4)
    else:  # with cash
        n = int(rng.integers(2, 60))
        mv = rng.lognormal(10.0, 1.0, size=n)
        if rng.random() < 0.3:
            mv[rng.integers(0, n)] *= -1.0
        # cash covers any short's proceeds, plus a real cash balance on top
        cash = float(-mv[mv < 0].sum()) + float(np.abs(mv).sum()) * rng.uniform(0.05, 2.0)
    return mv, float(cash)


@pytest.mark.parametrize("seed", range(200))
def test_contributions_reconcile_on_random_books(seed: int) -> None:
    rng = np.random.default_rng(seed)
    kind = BOOK_KINDS[seed % len(BOOK_KINDS)]
    mv, cash = _random_book(rng, kind)
    n = mv.shape[0]
    X, F, d = _random_model(rng, n)

    # Some books carry holdings the model can't price; they only move coverage.
    n_unmodeled = int(rng.integers(0, 3)) if kind != "single name" else 0
    unmodeled_mv = rng.lognormal(9.0, 1.0, size=n_unmodeled)
    all_w = holding_weights(np.concatenate([mv, unmodeled_mv]), cash)
    w, unmodeled_w = all_w[:n], all_w[n:]

    if kind == "long-only":
        assert np.all(w > 0)
    if kind == "long/short":
        assert np.any(w > 0) and np.any(w < 0)
    if kind == "with cash":
        assert all_w.sum() < 1.0

    r = decompose_portfolio_risk(w, X, F, d, unmodeled_weights=unmodeled_w)
    vol = r.total_volatility

    # Totals agree with the full covariance, computed the slow way.
    sigma = X @ F @ X.T + np.diag(d)
    assert r.total_variance == pytest.approx(float(w @ sigma @ w), rel=1e-10, abs=1e-15)
    assert r.total_variance == pytest.approx(r.factor_variance + r.specific_variance)
    assert vol == pytest.approx(np.sqrt(r.total_variance))
    assert vol > 0

    factor_components = sum(c.component_risk for c in r.factor_contributions)
    assert abs(factor_components + r.specific_contribution.component_risk - vol) <= 1e-6
    assert abs(sum(c.component_risk for c in r.holding_contributions) - vol) <= 1e-6

    factor_pct = sum(c.percentage_of_total_risk for c in r.factor_contributions)
    assert abs(factor_pct + r.specific_contribution.percentage_of_total_risk - 1.0) <= 1e-6
    assert abs(sum(c.percentage_of_total_risk for c in r.holding_contributions) - 1.0) <= 1e-6

    assert r.reconciliation_tolerance == RECONCILIATION_TOLERANCE == 1e-6
    assert 0.0 <= r.reconciliation_residual <= r.reconciliation_tolerance
    assert r.reconciled

    # Contributions are what they say they are.
    b = X.T @ w
    assert [c.exposure for c in r.factor_contributions] == pytest.approx(list(b))
    assert [c.portfolio_weight for c in r.holding_contributions] == pytest.approx(list(w))
    for c in r.holding_contributions:
        assert c.component_risk == pytest.approx(c.portfolio_weight * c.marginal_risk)
    for c in r.factor_contributions:
        assert c.component_risk == pytest.approx(c.exposure * c.marginal_risk)

    gross = np.abs(w).sum()
    assert r.coverage == pytest.approx(gross / (gross + np.abs(unmodeled_w).sum()))


def test_two_holding_example_matches_hand_calculation() -> None:
    # One factor with 20% vol; A has beta 1 and 10% specific vol, B beta 0.5 and 20%.
    w = [0.6, 0.4]
    r = decompose_portfolio_risk(
        w,
        [[1.0], [0.5]],
        [[0.04]],
        [0.01, 0.04],
        factor_ids=["MARKET"],
        security_ids=["A", "B"],
    )
    # b = 0.8; factor var = 0.04 * 0.64; specific = 0.36*0.01 + 0.16*0.04
    assert r.factor_variance == pytest.approx(0.0256)
    assert r.specific_variance == pytest.approx(0.0100)
    assert r.total_variance == pytest.approx(0.0356)
    vol = np.sqrt(0.0356)
    assert r.total_volatility == pytest.approx(vol)
    assert r.factor_share == pytest.approx(0.0256 / 0.0356)
    assert r.specific_share == pytest.approx(0.0100 / 0.0356)

    (market,) = r.factor_contributions
    assert market.factor_id == "MARKET"
    assert market.exposure == pytest.approx(0.8)
    assert market.marginal_risk == pytest.approx(0.04 * 0.8 / vol)
    assert market.component_risk == pytest.approx(0.0256 / vol)
    assert r.specific_contribution.component_risk == pytest.approx(0.01 / vol)

    a, b = r.holding_contributions
    # (Σw)_A = 1*0.04*0.8 + 0.01*0.6 = 0.038; (Σw)_B = 0.5*0.04*0.8 + 0.04*0.4 = 0.032
    assert (a.security_id, b.security_id) == ("A", "B")
    assert a.marginal_risk == pytest.approx(0.038 / vol)
    assert b.marginal_risk == pytest.approx(0.032 / vol)
    assert a.component_risk == pytest.approx(0.6 * 0.038 / vol)
    assert a.percentage_of_total_risk == pytest.approx(0.6 * 0.038 / 0.0356)
    assert r.coverage == 1.0


def test_weights_are_market_value_over_nav_including_cash() -> None:
    # Long 100, short 50, cash 50: NAV 100.
    assert holding_weights([100.0, -50.0], cash=50.0) == pytest.approx([1.0, -0.5])
    assert holding_weights([30.0, 20.0], cash=50.0) == pytest.approx([0.3, 0.2])
    with pytest.raises(ValueError, match="NAV"):
        holding_weights([-100.0], cash=50.0)
    with pytest.raises(ValueError, match="NAV"):
        holding_weights([], cash=0.0)


def test_coverage_is_by_gross_weight() -> None:
    assert gross_coverage([0.5, -0.2], [0.3]) == pytest.approx(0.7)
    assert gross_coverage([0.5], [-0.5]) == pytest.approx(0.5)
    assert gross_coverage([0.4], []) == 1.0
    assert gross_coverage([], []) == 0.0

    r = decompose_portfolio_risk(
        [0.5, -0.2], [[1.0], [1.0]], [[0.04]], [0.01, 0.01], unmodeled_weights={"XYZ": 0.3}
    )
    assert r.coverage == pytest.approx(0.7)


def test_cash_only_book_has_no_risk_and_reconciles() -> None:
    w = holding_weights([0.0, 0.0], cash=1000.0)
    r = decompose_portfolio_risk(w, np.ones((2, 3)), np.eye(3) * 0.01, [0.04, 0.04])
    assert r.total_variance == 0.0
    assert r.total_volatility == 0.0
    assert all(c.component_risk == 0.0 for c in r.factor_contributions)
    assert all(c.percentage_of_total_risk == 0.0 for c in r.holding_contributions)
    assert r.specific_contribution.component_risk == 0.0
    assert r.reconciliation_residual == 0.0 and r.reconciled

    empty = decompose_portfolio_risk([], [], np.eye(2) * 0.01, [])
    assert empty.total_volatility == 0.0
    assert len(empty.factor_contributions) == 2
    assert empty.holding_contributions == []
    assert empty.coverage == 0.0


def test_result_serializes_for_the_api() -> None:
    r = decompose_portfolio_risk(
        [0.5, 0.5], [[1.0, 0.0], [0.0, 1.0]], [[0.04, 0.01], [0.01, 0.09]], [0.02, 0.03],
        factor_ids=["MARKET", "SIZE"], security_ids=["AAPL", "XOM"],
    )
    payload = dataclasses.asdict(r)
    assert set(payload) >= {
        "total_variance", "total_volatility", "factor_variance", "specific_variance",
        "coverage", "factor_contributions", "specific_contribution",
        "holding_contributions", "reconciliation_residual", "reconciliation_tolerance",
    }
    assert payload["factor_contributions"][1]["factor_id"] == "SIZE"
    assert payload["holding_contributions"][0]["security_id"] == "AAPL"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (([0.5, 0.5], [[1.0]], [[0.04]], [0.01, 0.01]), "exposures"),
        (([0.5], [[1.0, 0.0]], [[0.04]], [0.01]), "factor_covariance"),
        (([0.5], [[1.0]], [[0.04]], [0.01, 0.02]), "specific_variances"),
        (([0.5], [[1.0]], [[0.04]], [-0.01]), "non-negative"),
        (([np.nan], [[1.0]], [[0.04]], [0.01]), "finite"),
        (([0.5, 0.5], np.eye(2), [[0.04, 0.01], [0.02, 0.04]], [0.01, 0.01]), "symmetric"),
        (([1.0, 0.0], np.eye(2), [[-0.04, 0.0], [0.0, 0.04]], [0.0, 0.0]), "PSD"),
    ],
)
def test_bad_inputs_are_rejected(args, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        decompose_portfolio_risk(*args)


def test_id_lengths_are_checked() -> None:
    with pytest.raises(ValueError, match="factor_ids"):
        decompose_portfolio_risk([1.0], [[1.0]], [[0.04]], [0.01], factor_ids=["A", "B"])
    with pytest.raises(ValueError, match="security_ids"):
        decompose_portfolio_risk([1.0], [[1.0]], [[0.04]], [0.01], security_ids=[])
