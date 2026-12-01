"""Realized factor attribution of a book over a period (Batch 3, §16).

What explained the book's past returns, from a stored risk version's factor
returns and the book's holdings' returns; not predicted risk.

Per trading day ``t``, with the weights ``w`` the book held that day:

- book return ``R_t = Σ w_i r_i,t`` over priced holdings (cash returns 0; a
  holding with no return that day counts as 0);
- factor contribution ``X_k f_k,t``: the book's exposure to factor ``k``
  (``Σ w_i x_i,k`` over modeled holdings, with the version's exposures) times
  that day's factor return (0 on a day the factor has none);
- specific ``Σ w_i u_i,t`` over modeled holdings, ``u`` being each holding's
  residual against the version's factor returns (``model_book``);
- explained = factor + specific, and the unexplained residual
  ``R_t - explained``: unmodeled holdings' returns, and days a factor return
  or a holding's return is missing. The identity is exact each day.

Days are linked over the period with Carino log-linking: each day's
contributions are scaled by ``k_t / K`` (``k_t = ln(1 + R_t) / R_t``,
``K = ln(1 + R) / R`` for the compounded period return ``R``), so the period
contributions sum exactly to ``R``. Plain summing would leave the
compounding gap, which would read as residual.

Weights per day come from the book's dated snapshots: the latest with
``as_of`` on or before the day, held (rebalanced daily to those weights, no
drift) until the next; days before the earliest snapshot use its weights. The
exposures are the version's, held fixed over the window. The benchmark leg
holds the benchmark's weights over the period, and active = book - benchmark,
bucket by bucket. Computed on request; nothing is stored.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from tradingagents.factor_intelligence import prices
from tradingagents.factor_intelligence.active_risk import (
    DEFAULT_BENCHMARK_ID,
    Benchmark,
    benchmark as find_benchmark,
)
from tradingagents.factor_intelligence.factor_returns import (
    UniverseExposures,
    fixture_universe_exposures,
)
from tradingagents.factor_intelligence.portfolio_risk import (
    BookNotWeightableError,
    ModeledBook,
    _version_summary,
    factor_names,
    model_book,
)
from tradingagents.factor_intelligence.risk_model import StoredRiskModel
from tradingagents.factor_intelligence.schemas import (
    AttributionDayLegOut,
    AttributionDayOut,
    AttributionFactorOut,
    AttributionPeriodOut,
    AttributionSnapshotOut,
    AttributionTotalsOut,
    LowConfidenceHolding,
    PortfolioFactorAttributionReport,
    UnmodeledHolding,
)
from tradingagents.portfolio.schemas import Portfolio, Position

ATTRIBUTION_LABEL = "Realized attribution: what explained past returns, not predicted risk"

PERIODS = ("mtd", "qtd", "ytd", "custom")
DEFAULT_PERIOD = "mtd"

FIXED_EXPOSURES_ATTRIBUTION_DISCLOSURE = (
    "Exposures are the risk model version's, as of its effective date, held "
    "fixed over the whole period: each day's factor contribution is the book's "
    "exposure at that day's weights times that day's factor return. How the "
    "holdings' exposures drifted during the period is not modeled; that "
    "difference lands in the specific return."
)
HELD_WEIGHTS_DISCLOSURE = (
    "Weights: each day uses the book's latest dated snapshot on or before that "
    "day, held until the next snapshot and rebalanced daily to its weights (no "
    "drift from price moves). Days before the earliest snapshot use the earliest "
    "snapshot's weights, so a book with only today's snapshot is today's weights "
    "held over the whole period. Cash returns zero."
)
LINKING_DISCLOSURE = (
    "Daily contributions are linked over the period with Carino log-linking, so "
    "factor, specific and residual sum exactly to the compounded period return."
)
RESIDUAL_DISCLOSURE = (
    "The unexplained residual is the book's return minus the factor and "
    "specific contributions: the returns of unmodeled holdings, and days a "
    "factor return or a holding's return is missing (a missing return counts "
    "as zero)."
)
BENCHMARK_ATTRIBUTION_DISCLOSURE = (
    "The benchmark leg holds the benchmark's stored cap weights over the whole "
    "period. Active is book minus benchmark, bucket by bucket, each leg linked "
    "on its own, so the active buckets sum to the book's compounded return "
    "minus the benchmark's."
)


class AttributionError(ValueError):
    """The attribution asked for cannot be computed (an API 422)."""


class AttributionPeriodError(AttributionError):
    """The period is malformed or outside the risk version's window."""


# --------------------------------------------------------------------------
# The period


@dataclass(frozen=True)
class AttributionPeriod:
    kind: str
    start_date: str
    end_date: str
    anchor_date: str
    window_first_date: str
    window_last_date: str
    days: list[str]  # the window's trading days in [start_date, end_date]

    def out(self) -> AttributionPeriodOut:
        return AttributionPeriodOut(
            kind=self.kind,
            start_date=self.start_date,
            end_date=self.end_date,
            first_day=self.days[0],
            last_day=self.days[-1],
            trading_days=len(self.days),
            anchor_date=self.anchor_date,
            window_first_date=self.window_first_date,
            window_last_date=self.window_last_date,
        )


def _iso(value: str | date, name: str) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise AttributionPeriodError(f"{name} {value!r} is not a YYYY-MM-DD date") from exc


def resolve_period(
    window_dates: Sequence[str],
    *,
    anchor: str | None = None,
    period: str | None = None,
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> AttributionPeriod:
    """The trading days of the period, in the version's factor-return window.

    ``period`` is ``mtd``, ``qtd`` or ``ytd`` (default ``mtd``), counted back
    from ``anchor`` (the version's data cutoff; else the window's last date),
    or ``custom``, which ``start_date`` implies: from ``start_date`` to
    ``end_date`` (default: the anchor). Raises ``AttributionPeriodError`` for
    a malformed request, a period reaching outside the window (naming the
    window's first and last dates), or one with no trading days.
    """
    dates = sorted(str(d) for d in window_dates)
    if not dates:
        raise AttributionPeriodError("the risk model version has no factor-return dates")
    first, last = dates[0], dates[-1]
    anchor_day = min(_iso(anchor, "data cutoff"), last) if anchor else last

    dated = start_date is not None or end_date is not None
    kind = (period or ("custom" if dated else DEFAULT_PERIOD)).lower()
    if kind not in PERIODS:
        raise AttributionPeriodError(
            f"unknown period {period!r}; use one of {', '.join(PERIODS)}"
        )
    if dated and kind != "custom":
        raise AttributionPeriodError(
            f"pass period={kind} or start_date/end_date, not both"
        )
    if kind == "custom":
        if start_date is None:
            raise AttributionPeriodError("a custom period needs start_date")
        start = _iso(start_date, "start_date")
        end = _iso(end_date, "end_date") if end_date is not None else anchor_day
    else:
        a = date.fromisoformat(anchor_day)
        if kind == "mtd":
            s = a.replace(day=1)
        elif kind == "qtd":
            s = date(a.year, 3 * ((a.month - 1) // 3) + 1, 1)
        else:
            s = date(a.year, 1, 1)
        start, end = s.isoformat(), anchor_day
    if start > end:
        raise AttributionPeriodError(f"start_date {start} is after end_date {end}")
    if start < first or end > last:
        raise AttributionPeriodError(
            f"the period {start} to {end} is outside the risk model's factor-return "
            f"window, {first} to {last}; choose dates inside it"
        )
    days = [d for d in dates if start <= d <= end]
    if not days:
        raise AttributionPeriodError(f"no trading days between {start} and {end}")
    return AttributionPeriod(
        kind=kind,
        start_date=start,
        end_date=end,
        anchor_date=anchor_day,
        window_first_date=first,
        window_last_date=last,
        days=days,
    )


# --------------------------------------------------------------------------
# Weights per day


@dataclass(frozen=True)
class DatedSnapshot:
    """A dated snapshot of the book: its weights are held from ``as_of``."""

    snapshot_id: str
    as_of: str
    portfolio: Portfolio
    current: bool = False


def snapshot_schedule(days: Sequence[str], snapshots: Sequence[DatedSnapshot]) -> list[int]:
    """For each day, the index (into ``snapshots``, sorted by ``as_of``) of the
    snapshot whose weights the book held: the latest on or before the day,
    else the earliest."""
    if not snapshots:
        raise AttributionError("the book has no dated snapshot")
    dates = [s.as_of for s in snapshots]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise ValueError("snapshots must be sorted by as_of, one per date")
    out = []
    for d in days:
        idx = 0
        for i, s in enumerate(dates):
            if s <= d:
                idx = i
        out.append(idx)
    return out


# --------------------------------------------------------------------------
# Daily attribution and Carino linking


@dataclass(frozen=True)
class DailyLeg:
    """One leg's daily attribution: rows are days, factor columns ``codes``."""

    days: list[str]
    codes: list[str]
    realized: np.ndarray  # (n,)
    factors: np.ndarray  # (n, k)
    specific: np.ndarray  # (n,)
    exposures: np.ndarray  # (n, k): that day's exposures

    @property
    def factor_total(self) -> np.ndarray:
        return self.factors.sum(axis=1)

    @property
    def explained(self) -> np.ndarray:
        return self.factor_total + self.specific

    @property
    def residual(self) -> np.ndarray:
        return self.realized - self.explained

    def minus(self, other: DailyLeg) -> DailyLeg:
        return DailyLeg(
            days=self.days,
            codes=self.codes,
            realized=self.realized - other.realized,
            factors=self.factors - other.factors,
            specific=self.specific - other.specific,
            exposures=self.exposures - other.exposures,
        )


def _finite(a: np.ndarray) -> np.ndarray:
    return np.where(np.isfinite(a), a, 0.0)


def book_daily(book: ModeledBook, days: Sequence[str]) -> DailyLeg:
    """``book``'s daily attribution on ``days`` (version dates) at its weights."""
    days = list(days)
    codes = book.factor_codes
    model = book.model
    F = _finite(
        model.factor_returns.reindex(index=days, columns=codes).to_numpy(dtype=float)
    )
    priced = list(book.weights)
    if book.returns is not None and priced:
        returns = book.returns.copy()
        returns.index = model.factor_returns.index
        R = _finite(returns.reindex(index=days, columns=priced).to_numpy(dtype=float))
        realized = R @ np.array([book.weights[s] for s in priced], dtype=float)
    else:
        realized = np.zeros(len(days))
    if book.modeled:
        w = np.array([m.weight for m in book.modeled], dtype=float)
        X = w @ np.array([m.exposures for m in book.modeled], dtype=float)
        U = _finite(book.residuals.reindex(index=days, columns=book.symbols).to_numpy(dtype=float))
        specific = U @ w
    else:
        X = np.zeros(len(codes))
        specific = np.zeros(len(days))
    return DailyLeg(
        days=days,
        codes=list(codes),
        realized=np.asarray(realized, dtype=float),
        factors=F * X,
        specific=np.asarray(specific, dtype=float),
        exposures=np.tile(X, (len(days), 1)),
    )


def stitch(legs: Sequence[DailyLeg], schedule: Sequence[int], days: Sequence[str]) -> DailyLeg:
    """One leg over ``days`` taking day ``t``'s row from ``legs[schedule[t]]``
    (each leg computed over all ``days``)."""
    rows = np.arange(len(days))
    pick = np.asarray(schedule)

    def take(attr: str) -> np.ndarray:
        stacked = np.stack([getattr(leg, attr) for leg in legs])
        return stacked[pick, rows]

    return DailyLeg(
        days=list(days),
        codes=legs[0].codes,
        realized=take("realized"),
        factors=take("factors"),
        specific=take("specific"),
        exposures=take("exposures"),
    )


def carino_scales(daily_returns: np.ndarray) -> tuple[float, np.ndarray]:
    """The compounded return of ``daily_returns`` and each day's Carino scale
    ``k_t / K``: scaled daily contributions sum to the compounded return."""
    r = np.asarray(daily_returns, dtype=float)
    if np.any(r <= -1):
        raise AttributionError("a daily return of -100% or worse cannot be log-linked")
    logs = np.log1p(r)
    total = float(np.expm1(logs.sum()))
    nonzero = r != 0
    k = np.ones_like(r)
    k[nonzero] = logs[nonzero] / r[nonzero]
    big_k = math.log1p(total) / total if total != 0 else 1.0
    return total, k / big_k


@dataclass(frozen=True)
class LinkedLeg:
    realized: float
    factors: np.ndarray  # (k,)
    specific: float
    residual: float
    exposures: np.ndarray  # (k,): mean over the days

    @property
    def factor_total(self) -> float:
        return float(self.factors.sum())

    @property
    def explained(self) -> float:
        return self.factor_total + self.specific

    def minus(self, other: LinkedLeg) -> LinkedLeg:
        return LinkedLeg(
            realized=self.realized - other.realized,
            factors=self.factors - other.factors,
            specific=self.specific - other.specific,
            residual=self.residual - other.residual,
            exposures=self.exposures - other.exposures,
        )


def link(leg: DailyLeg) -> LinkedLeg:
    """``leg``'s period totals, Carino-linked."""
    total, scale = carino_scales(leg.realized)
    return LinkedLeg(
        realized=total,
        factors=scale @ leg.factors,
        specific=float(scale @ leg.specific),
        residual=float(scale @ leg.residual),
        exposures=leg.exposures.mean(axis=0),
    )


# --------------------------------------------------------------------------
# The report


def _totals_out(model: StoredRiskModel, codes: list[str], leg: LinkedLeg) -> AttributionTotalsOut:
    factor_total = leg.factor_total
    return AttributionTotalsOut(
        realized=leg.realized,
        factor_total=factor_total,
        specific=leg.specific,
        explained=leg.explained,
        residual=leg.residual,
        factors=[
            AttributionFactorOut(
                factor_id=factor_names(model, code)[0],
                factor_code=code,
                factor_name=factor_names(model, code)[1],
                exposure=float(leg.exposures[j]),
                contribution=float(leg.factors[j]),
            )
            for j, code in enumerate(codes)
        ],
        reconciliation_residual=factor_total + leg.specific + leg.residual - leg.realized,
    )


def _day_leg(leg: DailyLeg, t: int) -> AttributionDayLegOut:
    factors = leg.factors[t]
    return AttributionDayLegOut(
        realized=float(leg.realized[t]),
        factor_total=float(factors.sum()),
        specific=float(leg.specific[t]),
        explained=float(factors.sum() + leg.specific[t]),
        residual=float(leg.residual[t]),
        factors={c: float(factors[j]) for j, c in enumerate(leg.codes)},
    )


def benchmark_portfolio(bench: Benchmark, as_of: str) -> Portfolio:
    """The benchmark as a fully invested book at its weights (NAV 1)."""
    return Portfolio(
        as_of=as_of,
        cash=0.0,
        positions=[
            Position(symbol=s, quantity=w, current_price=1.0) for s, w in bench.weights.items()
        ],
    )


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def portfolio_factor_attribution(
    snapshots: Sequence[DatedSnapshot],
    model: StoredRiskModel,
    period: AttributionPeriod,
    *,
    workspace_id: str,
    portfolio_id: str,
    benchmark_id: str = DEFAULT_BENCHMARK_ID,
    requested_source: str | None = None,
    universe: UniverseExposures | None = None,
    load_returns: Callable[..., prices.HoldingReturns] | None = None,
) -> PortfolioFactorAttributionReport:
    """Realized attribution over ``period`` of the book whose dated
    ``snapshots`` (sorted by ``as_of``, one per date) give its weights, and of
    the benchmark ``benchmark_id``, with the stored risk version ``model``.

    Raises ``active_risk.UnknownBenchmarkError`` for an unknown benchmark,
    ``BookNotWeightableError`` when a snapshot whose weights are used has no
    positive NAV, and ``AttributionError`` when the days cannot be linked.
    """
    universe = universe or fixture_universe_exposures(as_of=model.version.effective_date)
    bench = find_benchmark(benchmark_id, universe)
    days = period.days
    schedule = snapshot_schedule(days, snapshots)
    used = sorted(set(schedule))

    books: dict[int, ModeledBook] = {}
    for i in used:
        snap = snapshots[i]
        try:
            books[i] = model_book(
                snap.portfolio,
                model,
                requested_source=requested_source,
                universe=universe,
                load_returns=load_returns,
            )
        except BookNotWeightableError as exc:
            raise BookNotWeightableError(
                f"snapshot {snap.snapshot_id} ({snap.as_of}): {exc}"
            ) from exc
    codes = books[used[-1]].factor_codes
    daily_by_snapshot = {i: book_daily(books[i], days) for i in used}
    position = {i: n for n, i in enumerate(used)}
    book_leg = stitch(
        [daily_by_snapshot[i] for i in used], [position[i] for i in schedule], days
    )

    bench_book = model_book(
        benchmark_portfolio(bench, model.version.effective_date),
        model,
        requested_source=requested_source,
        universe=universe,
        load_returns=load_returns,
    )
    bench_leg = book_daily(bench_book, days)
    active_leg = book_leg.minus(bench_leg)

    book_linked = link(book_leg)
    bench_linked = link(bench_leg)
    active_linked = book_linked.minus(bench_linked)

    first_as_of = snapshots[used[0]].as_of
    later = sum(1 for d in days if d < snapshots[0].as_of)
    snapshot_rows = []
    for i in used:
        snap, book = snapshots[i], books[i]
        held_days = [d for d, s in zip(days, schedule, strict=True) if s == i]
        snapshot_rows.append(
            AttributionSnapshotOut(
                snapshot_id=snap.snapshot_id,
                as_of=snap.as_of,
                first_day=held_days[0],
                last_day=held_days[-1],
                days=len(held_days),
                days_before_as_of=sum(1 for d in held_days if d < snap.as_of),
                current=snap.current,
                nav=book.nav,
                cash_weight=book.cash_weight,
                coverage=book.coverage,
                unmodeled=book.unmodeled,
            )
        )

    # Latest snapshot's entries first, then older ones' not already listed.
    unmodeled: dict[str, UnmodeledHolding] = {}
    low_confidence: dict[tuple[str, str], LowConfidenceHolding] = {}
    disclosures: list[str] = []
    for i in reversed(used):
        for u in books[i].unmodeled:
            unmodeled.setdefault(u.symbol, u)
        for c in books[i].low_confidence:
            low_confidence.setdefault((c.symbol, c.reason), c)
        disclosures.extend(books[i].disclosures)
    weights_note = HELD_WEIGHTS_DISCLOSURE
    if later:
        weights_note += (
            f" In this period {later} of {len(days)} trading days come before the "
            f"earliest snapshot ({first_as_of}) and use its weights."
        )
    disclosures = _unique(
        [
            *disclosures,
            FIXED_EXPOSURES_ATTRIBUTION_DISCLOSURE,
            weights_note,
            LINKING_DISCLOSURE,
            RESIDUAL_DISCLOSURE,
            bench.disclosure,
            BENCHMARK_ATTRIBUTION_DISCLOSURE,
        ]
    )

    coverage = float(np.mean([books[s].coverage for s in schedule]))
    return PortfolioFactorAttributionReport(
        portfolio_id=portfolio_id,
        workspace_id=workspace_id,
        effective_date=model.version.effective_date,
        label=ATTRIBUTION_LABEL,
        model_version=_version_summary(model),
        price_source=model.price_source,
        illustrative=model.illustrative,
        period=period.out(),
        book=_totals_out(model, codes, book_linked),
        benchmark=bench.out(),
        benchmark_attribution=_totals_out(model, codes, bench_linked),
        active=_totals_out(model, codes, active_linked),
        daily=[
            AttributionDayOut(
                date=d,
                snapshot_id=snapshots[schedule[t]].snapshot_id,
                book=_day_leg(book_leg, t),
                benchmark=_day_leg(bench_leg, t),
                active=_day_leg(active_leg, t),
            )
            for t, d in enumerate(days)
        ],
        snapshots=snapshot_rows,
        days_using_later_snapshot=later,
        coverage=coverage,
        unmodeled=sorted(unmodeled.values(), key=lambda u: u.symbol),
        low_confidence=sorted(low_confidence.values(), key=lambda c: (c.symbol, c.reason)),
        benchmark_coverage=bench_book.coverage,
        benchmark_unmodeled=bench_book.unmodeled,
        disclosures=disclosures,
    )
