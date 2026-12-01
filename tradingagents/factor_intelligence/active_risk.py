"""A book's active risk against a benchmark (Batch 3, §15).

The benchmark is one fixed proxy, ``us-large-cap-proxy-50``: the risk model's
50-name estimation universe, cap-weighted by the market caps the universe
already carries (its stored fixture fundamentals, the same weights
``portfolio_risk.market_portfolio_exposures`` uses). It is not SPY, not an
ETF and not a real index's constituents or weights.

Active weights are over the union of the book's and the benchmark's names:
book weight minus benchmark weight, so a benchmark name the book does not
hold has minus its benchmark weight, and a holding outside the benchmark has
its book weight. Cash is in the book's NAV and is no holding, so a book with
cash is net underweight the benchmark by its cash weight.

Tracking error is ``decompose_portfolio_risk`` on the active weights: the
predicted annualized volatility of the book's return minus the benchmark's,
split into factor and specific parts and by factor and by name, reconciling
to the tracking error within the model's tolerance as total risk does.

Every name is scored by ``portfolio_risk.model_book`` (the book's holdings)
or, for a benchmark name not held, with the version's own exposures and
stored specific risk, as a held universe name is. A held name the model
cannot use is unmodeled, and its active weight counts only toward active
coverage. A benchmark name the version has no estimate for is listed in
``benchmark_unmodeled`` and left out of the benchmark's exposures.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from tradingagents.factor_intelligence import prices
from tradingagents.factor_intelligence.factor_returns import (
    UniverseExposures,
    fixture_universe_exposures,
)
from tradingagents.factor_intelligence.portfolio_risk import (
    ModeledBook,
    ModeledHolding,
    _version_summary,
    factor_names,
    holding_snapshot,
    model_book,
    universe_cap_weights,
    universe_holding,
    unmodeled_holding,
)
from tradingagents.factor_intelligence.risk_decomposition import decompose_portfolio_risk
from tradingagents.factor_intelligence.risk_model import StoredRiskModel
from tradingagents.factor_intelligence.schemas import (
    ActiveFactorExposureOut,
    ActiveHoldingContribution,
    ActiveSpecificContributionOut,
    BenchmarkOut,
    BenchmarkWeightOut,
    PortfolioActiveRiskReport,
    UnmodeledHolding,
)
from tradingagents.portfolio.schemas import Portfolio

US_LARGE_CAP_PROXY_ID = "us-large-cap-proxy-50"
US_LARGE_CAP_PROXY_LABEL = "US large-cap proxy (50 stocks)"
US_LARGE_CAP_PROXY_DESCRIPTION = (
    "The risk model's 50-stock estimation universe (five U.S. large caps in "
    "each of its ten sectors), weighted by market cap."
)
US_LARGE_CAP_PROXY_DISCLOSURE = (
    "Benchmark: a proxy built from this risk model's 50-stock estimation "
    "universe and the market caps stored with its fixture fundamentals: "
    "weights from stored market caps, not live index weights; not SPY."
)
DEFAULT_BENCHMARK_ID = US_LARGE_CAP_PROXY_ID

TRACKING_ERROR_DISCLOSURE = (
    "Tracking error is the model's predicted annualized volatility of the "
    "book's return minus the benchmark's, from today's weights; it is not the "
    "realized difference in returns. Active weights are the book's weights "
    "minus the benchmark's over every name in either, and cash, which the "
    "benchmark does not hold, is a net underweight."
)

# Active weights smaller than this are rounding (a book that holds a name at
# its benchmark weight) and are set to zero.
ACTIVE_WEIGHT_EPSILON = 1e-12
TOP_CONTRIBUTORS = 5


class UnknownBenchmarkError(ValueError):
    """No benchmark has this id."""


@dataclass(frozen=True)
class Benchmark:
    id: str
    label: str
    description: str
    disclosure: str
    weights: dict[str, float]  # symbol -> weight, summing to 1, in universe order
    market_caps: dict[str, float]

    def out(self) -> BenchmarkOut:
        return BenchmarkOut(
            id=self.id,
            label=self.label,
            description=self.description,
            constituent_count=len(self.weights),
            weights=[
                BenchmarkWeightOut(symbol=s, weight=w, market_cap=self.market_caps[s])
                for s, w in self.weights.items()
            ],
            disclosure=self.disclosure,
        )


def us_large_cap_proxy(universe: UniverseExposures) -> Benchmark:
    """The estimation universe weighted by its stored market caps. A name
    with no usable market cap would get no weight and is left out."""
    w = universe_cap_weights(universe)
    caps = np.asarray(universe.market_caps, dtype=float)
    keep = [i for i in range(len(universe.symbols)) if w[i] > 0]
    return Benchmark(
        id=US_LARGE_CAP_PROXY_ID,
        label=US_LARGE_CAP_PROXY_LABEL,
        description=US_LARGE_CAP_PROXY_DESCRIPTION,
        disclosure=US_LARGE_CAP_PROXY_DISCLOSURE,
        weights={universe.symbols[i]: float(w[i]) for i in keep},
        market_caps={universe.symbols[i]: float(caps[i]) for i in keep},
    )


BENCHMARKS: dict[str, Callable[[UniverseExposures], Benchmark]] = {
    US_LARGE_CAP_PROXY_ID: us_large_cap_proxy,
}


def check_benchmark_id(benchmark_id: str) -> None:
    """Raise ``UnknownBenchmarkError`` for an id that is not one of ``BENCHMARKS``."""
    if benchmark_id not in BENCHMARKS:
        raise UnknownBenchmarkError(
            f"unknown benchmark_id {benchmark_id!r}; known: {', '.join(BENCHMARKS)}"
        )


def benchmark(benchmark_id: str, universe: UniverseExposures) -> Benchmark:
    """The benchmark ``benchmark_id`` over ``universe``; raises
    ``UnknownBenchmarkError`` for an id that is not one of ``BENCHMARKS``."""
    check_benchmark_id(benchmark_id)
    return BENCHMARKS[benchmark_id](universe)


@dataclass(frozen=True)
class _ActiveName:
    symbol: str
    book_weight: float
    benchmark_weight: float
    holding: ModeledHolding  # its exposures and specific risk

    @property
    def active_weight(self) -> float:
        a = self.book_weight - self.benchmark_weight
        return 0.0 if abs(a) < ACTIVE_WEIGHT_EPSILON else a


def active_risk(
    book: ModeledBook,
    bench: Benchmark,
    *,
    workspace_id: str,
    portfolio_id: str,
) -> PortfolioActiveRiskReport:
    """Decompose ``book``'s tracking error against ``bench``."""
    model = book.model
    codes = book.factor_codes
    held = {m.symbol: m for m in book.modeled}
    book_unmodeled = {u.symbol for u in book.unmodeled}

    names: list[_ActiveName] = []
    benchmark_unmodeled: list[UnmodeledHolding] = []
    for m in book.modeled:
        names.append(_ActiveName(m.symbol, m.weight, bench.weights.get(m.symbol, 0.0), m))
    for symbol, bw in bench.weights.items():
        if symbol in held:
            continue
        if symbol in book_unmodeled:
            # Held but unmodeled: the benchmark's weight on it is unmodeled too.
            benchmark_unmodeled.append(
                next(u for u in book.unmodeled if u.symbol == symbol).model_copy(
                    update={"weight": bw}
                )
            )
            continue
        snapshot = holding_snapshot(symbol, as_of=book.as_of, market_value=None)
        got = universe_holding(model, book.universe, symbol, 0.0, snapshot)
        if isinstance(got, ModeledHolding):
            names.append(_ActiveName(symbol, 0.0, bw, got))
        else:
            benchmark_unmodeled.append(unmodeled_holding(model, symbol, bw, got))
    names.sort(key=lambda n: n.symbol)
    benchmark_unmodeled.sort(key=lambda u: u.symbol)

    # Active weights the model cannot use count only toward active coverage:
    # a held name left out of the book (book weight minus any benchmark
    # weight), and a benchmark name not held (minus its benchmark weight).
    unmodeled_active = [
        u.weight - bench.weights.get(u.symbol, 0.0)
        for u in book.unmodeled
        if u.weight is not None
    ] + [-u.weight for u in benchmark_unmodeled if u.symbol not in book.weights]

    k = len(codes)
    X = np.array([n.holding.exposures for n in names]).reshape(len(names), k)
    active = np.array([n.active_weight for n in names])
    decomposition = decompose_portfolio_risk(
        active,
        X,
        book.covariance,
        [n.holding.specific_variance for n in names],
        factor_ids=codes,
        security_ids=[n.symbol for n in names],
        unmodeled_weights=unmodeled_active,
    )
    book_exposures = X.T @ np.array([n.book_weight for n in names])
    bench_exposures = X.T @ np.array([n.benchmark_weight for n in names])
    benchmark_coverage = float(sum(n.benchmark_weight for n in names))

    by_symbol = {n.symbol: n for n in names}
    holdings = []
    for c in decomposition.holding_contributions:
        n = by_symbol[c.security_id]
        holdings.append(
            ActiveHoldingContribution(
                symbol=n.symbol,
                portfolio_weight=n.book_weight,
                benchmark_weight=n.benchmark_weight,
                active_weight=n.active_weight,
                marginal_risk=c.marginal_risk,
                component_risk=c.component_risk,
                percentage_of_tracking_error=c.percentage_of_total_risk,
                held=n.symbol in held,
                in_benchmark=n.symbol in bench.weights,
                in_estimation_universe=n.holding.in_universe,
                exposure_method=n.holding.exposure_method,
            )
        )
    top = sorted(
        (h for h in holdings if h.component_risk != 0),
        key=lambda h: (-abs(h.component_risk), h.symbol),
    )[:TOP_CONTRIBUTORS]

    disclosures = [*book.disclosures, bench.disclosure, TRACKING_ERROR_DISCLOSURE]
    return PortfolioActiveRiskReport(
        portfolio_id=portfolio_id,
        workspace_id=workspace_id,
        effective_date=book.as_of,
        model_version=_version_summary(model),
        price_source=model.price_source,
        illustrative=model.illustrative,
        benchmark=bench.out(),
        nav=book.nav,
        cash_weight=book.cash_weight,
        tracking_error=decomposition.total_volatility,
        tracking_variance=decomposition.total_variance,
        factor_variance=decomposition.factor_variance,
        specific_variance=decomposition.specific_variance,
        factor_variance_share=decomposition.factor_share,
        specific_variance_share=decomposition.specific_share,
        coverage=book.coverage,
        active_coverage=decomposition.coverage,
        benchmark_coverage=benchmark_coverage,
        reconciliation_residual=decomposition.reconciliation_residual,
        reconciliation_tolerance=decomposition.reconciliation_tolerance,
        reconciled=decomposition.reconciled,
        factor_contributions=[
            ActiveFactorExposureOut(
                factor_id=factor_names(model, c.factor_id)[0],
                factor_code=c.factor_id,
                factor_name=factor_names(model, c.factor_id)[1],
                book_exposure=float(book_exposures[j]),
                benchmark_exposure=float(bench_exposures[j]),
                active_exposure=c.exposure,
                marginal_risk=c.marginal_risk,
                component_risk=c.component_risk,
                percentage_of_tracking_error=c.percentage_of_total_risk,
            )
            for j, c in enumerate(decomposition.factor_contributions)
        ],
        specific_contribution=ActiveSpecificContributionOut(
            variance=decomposition.specific_contribution.variance,
            component_risk=decomposition.specific_contribution.component_risk,
            percentage_of_tracking_error=(
                decomposition.specific_contribution.percentage_of_total_risk
            ),
        ),
        holding_contributions=holdings,
        top_contributors=top,
        unmodeled=book.unmodeled,
        benchmark_unmodeled=benchmark_unmodeled,
        low_confidence=book.low_confidence,
        disclosures=disclosures,
    )


def portfolio_active_risk(
    portfolio: Portfolio,
    model: StoredRiskModel,
    *,
    workspace_id: str,
    portfolio_id: str,
    benchmark_id: str = DEFAULT_BENCHMARK_ID,
    requested_source: str | None = None,
    universe: UniverseExposures | None = None,
    load_returns: Callable[..., prices.HoldingReturns] | None = None,
) -> PortfolioActiveRiskReport:
    """``portfolio``'s active risk against ``benchmark_id`` with the stored
    risk version ``model``.

    Raises ``UnknownBenchmarkError`` for an unknown ``benchmark_id`` and
    ``portfolio_risk.BookNotWeightableError`` when the book's NAV is not
    positive.
    """
    universe = universe or fixture_universe_exposures(as_of=model.version.effective_date)
    bench = benchmark(benchmark_id, universe)
    book = model_book(
        portfolio,
        model,
        requested_source=requested_source,
        universe=universe,
        load_returns=load_returns,
    )
    return active_risk(book, bench, workspace_id=workspace_id, portfolio_id=portfolio_id)
