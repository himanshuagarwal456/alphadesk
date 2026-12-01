"""Daily price history for the Batch 2 risk model.

``load_price_history`` returns aligned daily simple returns (dates x symbols)
for the estimation universe plus any extra symbols (the user's holdings), with
the source and observation count of every symbol.

Sources:

- ``live``: the cached yfinance downloader
  (``tradingagents.dataflows.stockstats_utils.load_ohlcv``: auto-adjusted, one
  cache file per symbol per day), fetched on a small thread pool. A symbol whose
  fetch fails has no prices (source ``"none"``); it never gets synthetic prices.
- ``fixture``: seeded synthetic prices (``synthetic_returns``), always labelled
  illustrative.
- ``auto`` (the default): live, unless fewer than 90% of the universe (45 of
  50) comes back with enough history; then the WHOLE request, universe and
  holdings alike, switches to fixture prices. One model never mixes live and
  synthetic prices.

``ALPHADESK_FACTOR_PRICE_SOURCE`` (auto, live, fixture) picks the source when
the caller does not, e.g. for the offline demo.

Synthetic prices come from planted daily factor returns on the fixture
exposures plus specific noise. The planted factor returns, exposures and
specific vols are exposed so the estimators can be tested for recovery.

Run ``python -m tradingagents.factor_intelligence.prices [SYMBOL ...]`` to
print a summary and a digest of the returns.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

from tradingagents.factor_intelligence.catalog import active_model_version
from tradingagents.factor_intelligence.exposures import build_security_exposures
from tradingagents.factor_intelligence.fixtures import (
    SHORT_HISTORY_FIXTURES,
    fixture_snapshot,
    fixture_universe,
    synthetic_snapshot_from_position,
)
from tradingagents.factor_intelligence.universe import (
    ESTIMATED_SECTOR_CODES,
    ESTIMATION_UNIVERSE,
)

logger = logging.getLogger(__name__)

PRICE_SOURCE_ENV = "ALPHADESK_FACTOR_PRICE_SOURCE"
PRICE_SOURCES = ("auto", "live", "fixture")
DEFAULT_PRICE_SOURCE = "auto"

# ~2 years of trading days.
DEFAULT_WINDOW = 504
# auto falls back unless at least this share of the universe has enough
# history live: ceil(0.9 * 50) = 45 names.
LIVE_UNIVERSE_SHARE = 0.9
# A name has "enough history" with at least this share of the window.
ENOUGH_HISTORY_SHARE = 0.75
# First live request is ~50+ downloads; keep the pool small for Yahoo's limits.
DEFAULT_MAX_WORKERS = 6
DEFAULT_SEED = 31

TRADING_DAYS_PER_YEAR = 252

# Factors with planted returns: the market/style factors, then the estimated
# sectors. SECTOR_OTHER is not estimated (no universe names).
STYLE_FACTOR_CODES: tuple[str, ...] = (
    "MARKET",
    "SIZE",
    "VALUE",
    "GROWTH",
    "MOMENTUM",
    "QUALITY",
    "LOW_VOLATILITY",
    "LIQUIDITY",
    "DIVIDEND_YIELD",
)
PLANTED_FACTOR_CODES: tuple[str, ...] = STYLE_FACTOR_CODES + ESTIMATED_SECTOR_CODES
OTHER_SECTOR_CODE = "SECTOR_OTHER"
EXPOSURE_CODES: tuple[str, ...] = PLANTED_FACTOR_CODES + (OTHER_SECTOR_CODE,)

# Planted daily factor-return scales. Sectors share a common market move (the
# sector dummies carry the level, since MARKET is a z-scored beta).
_COMMON_DAILY_MEAN = 0.0003
_COMMON_DAILY_VOL = 0.009
_SECTOR_DAILY_VOL = 0.005
_STYLE_DAILY_VOL: dict[str, float] = {
    "MARKET": 0.006,
    "SIZE": 0.004,
    "VALUE": 0.0045,
    "GROWTH": 0.0045,
    "MOMENTUM": 0.006,
    "QUALITY": 0.003,
    "LOW_VOLATILITY": 0.0045,
    "LIQUIDITY": 0.0025,
    "DIVIDEND_YIELD": 0.003,
}
# Annual specific vol = this share of the fixture's trailing vol, clipped.
# Median total vol is ~26% a year. At this noise the daily WLS regression on
# the 50 names (factor_returns.py) recovers the sectors and MOMENTUM/GROWTH
# well (daily correlation ~0.85-0.95), SIZE and LIQUIDITY less well (~0.7-0.85;
# LIQUIDITY is neutralized against SIZE, exposures.py) and the collinear pair
# MARKET/LOW_VOLATILITY worst (~0.5-0.75): their exposures correlate at about
# -0.93. ``synthetic_returns(specific_scale=0.1)`` gives every planted factor
# above 0.95, which is what recovery tests use.
_SPECIFIC_VOL_SHARE = 0.4
_SPECIFIC_VOL_BOUNDS = (0.08, 0.30)
# Exposure values do not depend on the date; one fixed label keeps them cacheable.
_EXPOSURE_AS_OF = "2000-01-03"


@dataclass(frozen=True)
class CorrelatedSizeLiquidity:
    """Planted SIZE and LIQUIDITY daily returns correlated ``correlation``, at
    annual vols ``size_vol`` and ``liquidity_vol``, in place of the default
    independent ones (``planted_factor_returns(size_liquidity=...)``).

    The defaults are live-sized: on live prices the two estimated factor
    returns ran about 21% and 24% a year, correlated about 0.9.
    """

    correlation: float = 0.9
    size_vol: float = 0.21
    liquidity_vol: float = 0.24

    def __post_init__(self) -> None:
        if not (math.isfinite(self.correlation) and -1.0 <= self.correlation <= 1.0):
            raise ValueError(f"correlation must be in [-1, 1], got {self.correlation!r}")
        for vol in (self.size_vol, self.liquidity_vol):
            if not (math.isfinite(vol) and vol >= 0):
                raise ValueError(f"vols must be >= 0, got {vol!r}")


@dataclass(frozen=True)
class PriceHistory:
    """Aligned daily simple returns and where each column came from."""

    returns: pd.DataFrame  # dates x symbols; NaN where a symbol has no return
    symbol_source: dict[str, str]  # symbol -> "live" | "fixture" | "none"
    observations: dict[str, int]  # symbol -> non-missing returns in the window
    price_source: str  # "live" | "fixture": one source per model
    requested_source: str  # "auto" | "live" | "fixture"
    illustrative: bool  # True whenever the prices are synthetic
    as_of: str
    window: int
    universe: tuple[str, ...]
    universe_with_history: int  # universe names with >= min_history returns
    min_history: int
    fallback_reason: str | None = None

    @property
    def symbols(self) -> list[str]:
        return list(self.returns.columns)

    @property
    def unpriced_symbols(self) -> list[str]:
        return [s for s, src in self.symbol_source.items() if src == "none"]


@dataclass(frozen=True)
class SyntheticReturns:
    """Seeded synthetic returns and the truth they were planted from.

    ``returns = exposures @ factor_returns + specific_returns``, where a
    SECTOR_OTHER name loads on the equal-weight mean of the sector returns.
    ``exposures`` are the ones the returns were planted on.
    """

    returns: pd.DataFrame  # dates x symbols
    factor_returns: pd.DataFrame  # dates x PLANTED_FACTOR_CODES (daily)
    exposures: pd.DataFrame  # symbols x EXPOSURE_CODES
    specific_returns: pd.DataFrame  # dates x symbols
    specific_vols: pd.Series  # symbol -> daily specific vol
    seed: int

    @property
    def annual_specific_vols(self) -> pd.Series:
        return self.specific_vols * math.sqrt(TRADING_DAYS_PER_YEAR)


# --------------------------------------------------------------------------
# Source selection


def resolve_price_source(source: str | None = None) -> str:
    """The explicit ``source``, else ``ALPHADESK_FACTOR_PRICE_SOURCE``, else auto."""
    if source is not None:
        value = source.strip().lower()
        if value not in PRICE_SOURCES:
            raise ValueError(f"price source must be one of {PRICE_SOURCES}, got {source!r}")
        return value
    raw = os.environ.get(PRICE_SOURCE_ENV, "").strip().lower()
    if not raw:
        return DEFAULT_PRICE_SOURCE
    if raw not in PRICE_SOURCES:
        logger.warning(
            "%s=%r is not one of %s; using %s",
            PRICE_SOURCE_ENV,
            raw,
            PRICE_SOURCES,
            DEFAULT_PRICE_SOURCE,
        )
        return DEFAULT_PRICE_SOURCE
    return raw


def _normalize_symbols(symbols: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        symbol = str(raw).strip().upper()
        if symbol and symbol not in seen:
            seen.add(symbol)
            out.append(symbol)
    return out


# --------------------------------------------------------------------------
# Synthetic (fixture) prices


def symbol_seed(symbol: str, seed: int = DEFAULT_SEED) -> int:
    """Stable per-ticker seed (independent of PYTHONHASHSEED)."""
    digest = hashlib.sha256(f"{seed}:{symbol.strip().upper()}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _business_dates(as_of: str, window: int) -> pd.DatetimeIndex:
    return pd.bdate_range(end=pd.Timestamp(as_of).normalize(), periods=window)


def planted_factor_returns(
    dates: pd.DatetimeIndex,
    *,
    seed: int = DEFAULT_SEED,
    size_liquidity: CorrelatedSizeLiquidity | None = None,
) -> pd.DataFrame:
    """Daily factor returns the synthetic prices are generated from.

    With ``size_liquidity``, SIZE and LIQUIDITY are rebuilt from the same
    standard normal draws (SIZE's draw, then LIQUIDITY = ρ·SIZE's draw +
    sqrt(1-ρ²)·LIQUIDITY's draw) at the pair's vols; every other factor is
    exactly the default one.
    """
    rng = np.random.default_rng(seed)
    n = len(dates)
    common = rng.normal(_COMMON_DAILY_MEAN, _COMMON_DAILY_VOL, n)
    sectors = common[:, None] + rng.normal(0.0, _SECTOR_DAILY_VOL, (n, len(ESTIMATED_SECTOR_CODES)))
    style_vols = np.array([_STYLE_DAILY_VOL[c] for c in STYLE_FACTOR_CODES])
    draws = rng.standard_normal((n, len(STYLE_FACTOR_CODES)))
    styles = draws * style_vols
    if size_liquidity is not None:
        i_size = STYLE_FACTOR_CODES.index("SIZE")
        i_liq = STYLE_FACTOR_CODES.index("LIQUIDITY")
        rho = float(size_liquidity.correlation)
        root = math.sqrt(TRADING_DAYS_PER_YEAR)
        styles[:, i_size] = draws[:, i_size] * size_liquidity.size_vol / root
        styles[:, i_liq] = (
            rho * draws[:, i_size] + math.sqrt(1.0 - rho**2) * draws[:, i_liq]
        ) * (size_liquidity.liquidity_vol / root)
    return pd.DataFrame(
        np.hstack([styles, sectors]), index=dates, columns=list(PLANTED_FACTOR_CODES)
    )


def _exposure_frame(exposures) -> pd.DataFrame:
    rows: dict[str, dict[str, float]] = {}
    for exp in exposures:
        rows.setdefault(exp.symbol, {})[exp.factor_code] = float(exp.normalized_exposure)
    return pd.DataFrame.from_dict(rows, orient="index").reindex(
        columns=list(EXPOSURE_CODES), fill_value=0.0
    ).fillna(0.0)


def _exposure_model(neutralize: bool):
    """The Batch 1 model exposures are built with; ``neutralize=False``
    drops its neutralizations (raw LIQUIDITY, as before 1.1.0)."""
    model = active_model_version(as_of=_EXPOSURE_AS_OF)
    if neutralize:
        return model
    params = {**model.estimation_parameters, "neutralize": {}}
    return model.model_copy(update={"estimation_parameters": params})


@lru_cache(maxsize=2)
def _universe_exposures(neutralize: bool = True) -> pd.DataFrame:
    snaps = fixture_universe(list(ESTIMATION_UNIVERSE), as_of=_EXPOSURE_AS_OF)
    return _exposure_frame(build_security_exposures(snaps, model=_exposure_model(neutralize)))


def _snapshot_for(symbol: str):
    return fixture_snapshot(symbol, as_of=_EXPOSURE_AS_OF) or synthetic_snapshot_from_position(
        symbol, as_of=_EXPOSURE_AS_OF
    )


@lru_cache(maxsize=2048)
def _extra_exposure(symbol: str, neutralize: bool = True) -> tuple[float, ...]:
    """Exposures of a non-universe symbol, z-scored against universe + itself.

    One symbol at a time, so a holding's synthetic prices never depend on which
    other holdings were requested.
    """
    snaps = fixture_universe(list(ESTIMATION_UNIVERSE), as_of=_EXPOSURE_AS_OF)
    frame = _exposure_frame(
        build_security_exposures(
            [*snaps, _snapshot_for(symbol)], model=_exposure_model(neutralize)
        )
    )
    return tuple(float(v) for v in frame.loc[symbol])


def fixture_exposures(symbols: Sequence[str], *, neutralize: bool = True) -> pd.DataFrame:
    """Fixture exposures (symbols x EXPOSURE_CODES) used to plant returns.

    Universe names use the universe-only cross-section, so these are the
    exposures an estimator on the universe sees. ``neutralize=False`` gives
    them without the model's neutralizations (raw LIQUIDITY).
    """
    universe = _universe_exposures(neutralize)
    rows = {}
    for symbol in _normalize_symbols(symbols):
        if symbol in universe.index:
            rows[symbol] = universe.loc[symbol].to_numpy()
        else:
            rows[symbol] = np.array(_extra_exposure(symbol, neutralize))
    return pd.DataFrame.from_dict(rows, orient="index", columns=list(EXPOSURE_CODES))


def planted_specific_vols(symbols: Sequence[str]) -> pd.Series:
    """Daily specific vol of each symbol's synthetic prices."""
    lo, hi = _SPECIFIC_VOL_BOUNDS
    out = {}
    for symbol in _normalize_symbols(symbols):
        trailing = _snapshot_for(symbol).trailing_volatility or 0.30
        annual = min(max(_SPECIFIC_VOL_SHARE * trailing, lo), hi)
        out[symbol] = annual / math.sqrt(TRADING_DAYS_PER_YEAR)
    return pd.Series(out, dtype=float)


def synthetic_returns(
    symbols: Sequence[str],
    *,
    as_of: str | None = None,
    window: int = DEFAULT_WINDOW,
    seed: int = DEFAULT_SEED,
    specific_scale: float = 1.0,
    size_liquidity: CorrelatedSizeLiquidity | None = None,
) -> SyntheticReturns:
    """Deterministic synthetic daily returns: same inputs, same output.

    Factor returns come from ``seed``; each symbol's specific noise from a seed
    derived from its ticker, so any symbol gets prices and none depends on the
    others requested. Symbols in ``SHORT_HISTORY_FIXTURES`` only have their
    last N returns.

    ``specific_scale`` multiplies every specific vol (1.0, the default, is the
    prices everything else uses). Tests lower it to check that an estimator
    recovers factors the 50-name universe cannot tell apart at full noise
    (MARKET/LOW_VOLATILITY exposures are ~0.93 correlated).

    ``size_liquidity`` plants correlated, live-sized SIZE and LIQUIDITY
    returns (``planted_factor_returns``) on the raw, un-neutralized LIQUIDITY
    exposures (``fixture_exposures(neutralize=False)``), which is where those
    sizes come from: on live prices, regressing on raw exposures gave
    SIZE/LIQUIDITY returns of about 21%/24% a year correlated 0.9; the same
    returns seen through neutralized exposures are a smaller LIQUIDITY factor
    weakly (negatively) correlated with SIZE. ``exposures`` is then the raw
    exposures the returns were planted on. None, the default, keeps the
    independent returns on the model's own exposures that every other caller
    uses.
    """
    _check_window(window)
    if not math.isfinite(specific_scale) or specific_scale < 0:
        raise ValueError(f"specific_scale must be >= 0, got {specific_scale!r}")
    syms = _normalize_symbols(symbols)
    dates = _business_dates(as_of or date.today().isoformat(), window)
    factors = planted_factor_returns(dates, seed=seed, size_liquidity=size_liquidity)
    exposures = fixture_exposures(syms, neutralize=size_liquidity is None)
    vols = planted_specific_vols(syms) * float(specific_scale)

    loadings = factors.copy()
    loadings[OTHER_SECTOR_CODE] = factors[list(ESTIMATED_SECTOR_CODES)].mean(axis=1)
    common = loadings[list(EXPOSURE_CODES)].to_numpy() @ exposures.to_numpy().T

    specific = np.empty((window, len(syms)))
    for j, symbol in enumerate(syms):
        rng = np.random.default_rng(symbol_seed(symbol, seed))
        specific[:, j] = rng.standard_normal(window) * vols[symbol]

    returns = pd.DataFrame(common + specific, index=dates, columns=syms)
    specific_frame = pd.DataFrame(specific, index=dates, columns=syms)
    for symbol in syms:
        keep = SHORT_HISTORY_FIXTURES.get(symbol)
        if keep is not None and keep < window:
            returns.iloc[: window - keep, returns.columns.get_loc(symbol)] = np.nan
            specific_frame.iloc[: window - keep, specific_frame.columns.get_loc(symbol)] = np.nan
    return SyntheticReturns(
        returns=returns,
        factor_returns=factors,
        exposures=exposures,
        specific_returns=specific_frame,
        specific_vols=vols,
        seed=seed,
    )


# --------------------------------------------------------------------------
# Live prices


def _fetch_live_closes(symbol: str, as_of: str) -> pd.Series | None:
    """Daily closes from the cached yfinance downloader, or None.

    A blank or non-positive close stays as NaN, so the returns either side of
    it come out missing rather than as one return spanning two days.
    """
    from tradingagents.dataflows import stockstats_utils

    try:
        data = stockstats_utils.load_ohlcv(symbol, as_of)
    except Exception as exc:  # one bad symbol must not sink the model
        logger.warning("factor prices: live fetch failed for %s: %s", symbol, exc)
        return None
    if data is None or data.empty or "Close" not in data.columns or "Date" not in data.columns:
        return None
    dates = pd.to_datetime(data["Date"], errors="coerce")
    if getattr(dates.dt, "tz", None) is not None:
        dates = dates.dt.tz_localize(None)
    closes = pd.Series(
        pd.to_numeric(data["Close"], errors="coerce").to_numpy(),
        index=pd.DatetimeIndex(dates).normalize(),
    )
    closes = closes[closes.index.notna()]
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    closes = closes.where(closes > 0)
    return closes if closes.notna().sum() >= 2 else None


def _trading_calendar(
    closes: dict[str, pd.Series], calendar_syms: Sequence[str]
) -> pd.DatetimeIndex:
    """Weekday dates on which the universe (or, failing that, anything) traded.

    The window is counted in these dates. A holding that also trades at
    weekends (crypto) must not stretch it: its weekend rows are not here.
    """
    pool = [closes[s] for s in calendar_syms if s in closes] or list(closes.values())
    dates = pd.DatetimeIndex([])
    for series in pool:
        dates = dates.union(series.index[series.notna()])
    return dates[dates.dayofweek < 5]


def _returns_on_calendar(closes: pd.Series, calendar: pd.DatetimeIndex) -> pd.Series:
    """Simple returns on ``calendar``, which must hold at least two dates.

    Returns after the first date land on the next calendar date on or after
    them, compounded when several do (a crypto holding's Saturday and Sunday
    land on Monday). The first date is only the base and gets no return. A
    return that touches a missing close stays NaN, and so does the calendar
    day it lands on.
    """
    returns = closes.pct_change(fill_method=None)
    returns = returns[(returns.index > calendar[0]) & (returns.index <= calendar[-1])]
    if returns.empty:
        return pd.Series(np.nan, index=calendar)
    keys = calendar[calendar.searchsorted(returns.index, side="left")]
    if (keys == returns.index).all():
        return returns.reindex(calendar)
    compounded = (1.0 + returns).groupby(keys).prod() - 1.0
    compounded[returns.isna().groupby(keys).any()] = np.nan
    return compounded.reindex(calendar)


def _live_frame(
    symbols: list[str],
    *,
    as_of: str,
    window: int,
    max_workers: int,
    calendar_syms: Sequence[str] = (),
) -> pd.DataFrame:
    empty = pd.DataFrame(index=pd.DatetimeIndex([]), columns=symbols, dtype=float)
    if not symbols:
        return empty
    workers = max(1, min(max_workers, len(symbols)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="factor-prices") as pool:
        fetched = list(pool.map(lambda s: _fetch_live_closes(s, as_of), symbols))
    closes = {s: c for s, c in zip(symbols, fetched, strict=True) if c is not None}
    if not closes:
        return empty
    # One extra leading date: the base for the window's first return, dropped below.
    calendar = _trading_calendar(closes, calendar_syms)[-(window + 1):]
    if len(calendar) < 2:
        return empty
    frame = pd.DataFrame({s: _returns_on_calendar(c, calendar) for s, c in closes.items()})
    return frame.iloc[1:].reindex(columns=symbols).astype(float)


# --------------------------------------------------------------------------
# Entry point


def _check_window(window: int) -> None:
    if int(window) != window or window < 2:
        raise ValueError(f"window must be an integer >= 2, got {window!r}")


def default_min_history(window: int) -> int:
    return max(1, math.ceil(ENOUGH_HISTORY_SHARE * window))


def load_price_history(
    symbols: Iterable[str] = (),
    *,
    as_of: str | None = None,
    window: int = DEFAULT_WINDOW,
    source: str | None = None,
    universe: Sequence[str] = ESTIMATION_UNIVERSE,
    seed: int = DEFAULT_SEED,
    max_workers: int = DEFAULT_MAX_WORKERS,
    min_history: int | None = None,
) -> PriceHistory:
    """Daily simple returns for ``universe`` plus ``symbols`` (dates x symbols).

    Columns are the universe in order, then the extra symbols as given. Under
    ``auto``, the live result is kept only when at least 90% of the universe
    (of the symbols themselves, when ``universe`` is empty) has
    ``min_history`` returns (default: 75% of the window); otherwise every
    column comes from fixture prices.

    Live dates are the universe's weekday trading dates, so the window is
    ``window`` trading days whatever the holdings; a holding's weekend or
    holiday returns compound onto the next of those dates.
    """
    _check_window(window)
    requested = resolve_price_source(source)
    day = as_of or date.today().isoformat()
    universe_syms = _normalize_symbols(universe)
    all_syms = _normalize_symbols([*universe_syms, *symbols])
    threshold = default_min_history(window) if min_history is None else int(min_history)
    check_syms = universe_syms or all_syms
    required = math.ceil(LIVE_UNIVERSE_SHARE * len(check_syms))

    fallback_reason = None
    if requested == "fixture":
        frame = None
    else:
        frame = _live_frame(
            all_syms,
            as_of=day,
            window=window,
            max_workers=max_workers,
            calendar_syms=universe_syms,
        )
        counts = frame.notna().sum()
        with_history = sum(int(counts.get(s, 0)) >= threshold for s in check_syms)
        if requested == "auto" and with_history < required:
            fallback_reason = (
                f"only {with_history} of {len(check_syms)} universe names had "
                f"{threshold}+ days of live prices (need {required}); "
                "using illustrative fixture prices for every symbol"
            )
            logger.warning("factor prices: %s", fallback_reason)
            frame = None

    if frame is None:
        frame = synthetic_returns(all_syms, as_of=day, window=window, seed=seed).returns
        price_source = "fixture"
    else:
        price_source = "live"

    counts = frame.notna().sum()
    observations = {s: int(counts.get(s, 0)) for s in all_syms}
    symbol_source = {
        s: (price_source if observations[s] > 0 else "none") for s in all_syms
    }
    return PriceHistory(
        returns=frame,
        symbol_source=symbol_source,
        observations=observations,
        price_source=price_source,
        requested_source=requested,
        illustrative=price_source == "fixture",
        as_of=day,
        window=int(window),
        universe=tuple(universe_syms),
        universe_with_history=sum(observations[s] >= threshold for s in universe_syms),
        min_history=threshold,
        fallback_reason=fallback_reason,
    )


@dataclass(frozen=True)
class HoldingReturns:
    """Holdings' daily returns on a stored model's dates, from its price source."""

    returns: pd.DataFrame  # model dates x symbols; NaN where a symbol has no return
    symbol_source: dict[str, str]  # symbol -> "live" | "fixture" | "none"
    observations: dict[str, int]  # symbol -> non-missing returns on the model's dates
    price_source: str  # "live" | "fixture"


def load_holding_returns(
    symbols: Iterable[str],
    *,
    dates: Sequence[str],
    price_source: str,
    as_of: str,
    seed: int = DEFAULT_SEED,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> HoldingReturns:
    """Returns of ``symbols`` on ``dates`` (a stored risk model's return dates,
    oldest first), from that model's ``price_source``.

    Only the holdings are fetched, never the universe: the model already holds
    what it needs of the universe. ``live`` uses the cached downloader; a
    symbol whose fetch fails has no prices (source ``"none"``) and never gets
    synthetic ones. A live return lands on the next model date on or after it,
    compounded when several do, as in ``load_price_history``. ``fixture`` gives
    the same seeded synthetic returns ``load_price_history`` would.
    """
    if price_source not in ("live", "fixture"):
        raise ValueError(f"price_source must be live or fixture, got {price_source!r}")
    syms = _normalize_symbols(symbols)
    index = pd.DatetimeIndex(pd.to_datetime(list(dates))).normalize()
    if syms and len(index):
        if price_source == "fixture":
            frame = synthetic_returns(
                syms, as_of=as_of, window=len(index), seed=seed
            ).returns.reindex(index)
        else:
            workers = max(1, min(max_workers, len(syms)))
            with ThreadPoolExecutor(workers, thread_name_prefix="factor-prices") as pool:
                fetched = list(pool.map(lambda s: _fetch_live_closes(s, as_of), syms))
            columns = {}
            for symbol, closes in zip(syms, fetched, strict=True):
                if closes is None:
                    columns[symbol] = pd.Series(np.nan, index=index)
                    continue
                before = closes.index[closes.index < index[0]]
                base = before.max() if len(before) else index[0] - pd.Timedelta(days=1)
                calendar = pd.DatetimeIndex([base]).append(index)
                columns[symbol] = _returns_on_calendar(closes, calendar).iloc[1:]
            frame = pd.DataFrame(columns, index=index)
        frame = frame.reindex(columns=syms).astype(float)
    else:
        frame = pd.DataFrame(index=index, columns=syms, dtype=float)
    counts = frame.notna().sum()
    observations = {s: int(counts.get(s, 0)) for s in syms}
    return HoldingReturns(
        returns=frame,
        symbol_source={s: (price_source if observations[s] else "none") for s in syms},
        observations=observations,
        price_source=price_source,
    )


def returns_digest(frame: pd.DataFrame) -> str:
    """sha256 of the returns frame, for comparing runs."""
    payload = frame.to_csv(float_format="%.12g", date_format="%Y-%m-%d")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tradingagents.factor_intelligence.prices",
        description="Load factor-model price history and print a summary.",
    )
    parser.add_argument("symbols", nargs="*", help="extra symbols (holdings) beyond the universe")
    parser.add_argument("--as-of", default=None, help="last date, YYYY-MM-DD (default: today)")
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    parser.add_argument(
        "--source",
        choices=PRICE_SOURCES,
        default=None,
        help=f"default: ${PRICE_SOURCE_ENV}, else {DEFAULT_PRICE_SOURCE}",
    )
    parser.add_argument("--csv", default=None, help="also write the returns to this CSV path")
    args = parser.parse_args(argv)

    history = load_price_history(
        args.symbols, as_of=args.as_of, window=args.window, source=args.source
    )
    frame = history.returns
    summary = {
        "requested_source": history.requested_source,
        "price_source": history.price_source,
        "illustrative": history.illustrative,
        "fallback_reason": history.fallback_reason,
        "as_of": history.as_of,
        "window": history.window,
        "dates": len(frame.index),
        "first_date": frame.index.min().strftime("%Y-%m-%d") if len(frame.index) else None,
        "last_date": frame.index.max().strftime("%Y-%m-%d") if len(frame.index) else None,
        "universe_with_history": f"{history.universe_with_history}/{len(history.universe)}",
        "unpriced_symbols": history.unpriced_symbols,
        "returns_sha256": returns_digest(frame),
        "symbols": {
            s: {"source": history.symbol_source[s], "observations": history.observations[s]}
            for s in history.symbols
        },
    }
    print(json.dumps(summary, indent=2))
    if args.csv:
        frame.to_csv(args.csv, float_format="%.12g", date_format="%Y-%m-%d")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
