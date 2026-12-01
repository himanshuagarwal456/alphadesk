"""Batch 2 risk model: estimation universe, fixtures and price history.

No test here touches the network: ``load_ohlcv`` is patched to fail unless a
test installs its own fake.
"""

from __future__ import annotations

import json
import math
import threading
from collections import Counter

import numpy as np
import pandas as pd
import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.dataflows.symbol_utils import NoMarketDataError
from tradingagents.factor_intelligence import prices
from tradingagents.factor_intelligence.catalog import default_factor_definitions
from tradingagents.factor_intelligence.exposures import _sector_factor_code
from tradingagents.factor_intelligence.fixtures import (
    SHORT_HISTORY_FIXTURES,
    fixture_snapshot,
)
from tradingagents.factor_intelligence.universe import (
    ESTIMATED_SECTOR_CODES,
    ESTIMATION_UNIVERSE,
    UNIVERSE_BY_SECTOR,
    UNIVERSE_SECTOR,
)

AS_OF = "2026-11-27"
UNIVERSE = list(ESTIMATION_UNIVERSE)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Default to fixture prices and make any unpatched live fetch fail loudly."""
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


def _fake_ohlcv(*, days: int = 600, fail: set[str] = frozenset(), short: dict | None = None):
    """A stand-in for load_ohlcv: deterministic closes per symbol, up to curr_date."""
    short = short or {}
    calls: list[str] = []
    threads: set[str] = set()

    def load(symbol: str, curr_date: str) -> pd.DataFrame:
        calls.append(symbol)
        threads.add(threading.current_thread().name)
        if symbol in fail:
            raise NoMarketDataError(symbol, symbol, "Yahoo Finance returned no rows")
        n = short.get(symbol, days)
        dates = pd.bdate_range(end=curr_date, periods=n)
        rng = np.random.default_rng(sum(map(ord, symbol)))
        closes = 100.0 * np.cumprod(1.0 + rng.normal(0.0004, 0.015, n))
        return pd.DataFrame({"Date": dates, "Close": closes, "Volume": 1.0e6})

    load.calls = calls
    load.threads = threads
    return load


# --------------------------------------------------------------------------
# Universe and fixtures


def test_universe_is_fifty_names_five_per_estimated_sector() -> None:
    assert len(UNIVERSE) == 50
    assert len(set(UNIVERSE)) == 50
    counts = Counter(UNIVERSE_SECTOR[s] for s in UNIVERSE)
    assert set(counts) == set(ESTIMATED_SECTOR_CODES)
    assert all(n == 5 for n in counts.values())
    assert all(len(names) == 5 for names in UNIVERSE_BY_SECTOR.values())

    catalog_sectors = {
        f.code for f in default_factor_definitions() if f.category.value == "sector"
    }
    assert set(ESTIMATED_SECTOR_CODES) == catalog_sectors - {"SECTOR_OTHER"}
    assert "SECTOR_OTHER" not in counts


def test_every_universe_name_has_a_fixture_in_its_sector_and_no_etfs() -> None:
    for symbol in UNIVERSE:
        snap = fixture_snapshot(symbol, as_of=AS_OF)
        assert snap is not None, symbol
        assert snap.asset_type != "etf", symbol
        assert _sector_factor_code(snap.sector) == UNIVERSE_SECTOR[symbol], symbol
        assert snap.market_cap and snap.trailing_volatility and snap.beta, symbol
    assert "SPY" not in UNIVERSE and "GLD" not in UNIVERSE


def test_original_batch1_fixtures_are_unchanged() -> None:
    nvda = fixture_snapshot("NVDA", as_of=AS_OF)
    assert (nvda.market_cap, nvda.beta, nvda.momentum_12_1) == (3.1e12, 1.65, 0.70)
    spy = fixture_snapshot("SPY", as_of=AS_OF)
    assert spy.asset_type == "etf" and spy.sector is None
    for symbol in ("AAPL", "MSFT", "AMD", "JPM", "XOM", "NEE", "GLD"):
        assert fixture_snapshot(symbol, as_of=AS_OF) is not None


# --------------------------------------------------------------------------
# Synthetic prices


def test_fixture_prices_are_deterministic_and_seed_dependent() -> None:
    a = prices.load_price_history(["SPY"], as_of=AS_OF, source="fixture")
    b = prices.load_price_history(["SPY"], as_of=AS_OF, source="fixture")
    pd.testing.assert_frame_equal(a.returns, b.returns)
    other = prices.load_price_history(["SPY"], as_of=AS_OF, source="fixture", seed=7)
    assert not np.allclose(a.returns.to_numpy(), other.returns.to_numpy())

    assert a.price_source == "fixture" and a.illustrative is True
    assert a.returns.shape == (prices.DEFAULT_WINDOW, 51)
    assert list(a.returns.columns) == [*UNIVERSE, "SPY"]
    assert a.returns.index.is_monotonic_increasing
    assert a.returns.index[-1] == pd.Timestamp(AS_OF)
    assert set(a.symbol_source.values()) == {"fixture"}
    assert a.observations["AAPL"] == prices.DEFAULT_WINDOW
    assert a.universe_with_history == 50


def test_any_symbol_gets_prices_seeded_by_its_own_ticker() -> None:
    alone = prices.synthetic_returns(["ZZZZ"], as_of=AS_OF, window=120).returns["ZZZZ"]
    crowd = prices.synthetic_returns(["AAPL", "ZZZZ", "QQQQ"], as_of=AS_OF, window=120)
    pd.testing.assert_series_equal(alone, crowd.returns["ZZZZ"])
    assert not np.allclose(crowd.returns["ZZZZ"], crowd.returns["QQQQ"])
    assert crowd.returns["ZZZZ"].notna().all()
    assert prices.symbol_seed("ZZZZ") == prices.symbol_seed(" zzzz ")
    assert prices.symbol_seed("ZZZZ") != prices.symbol_seed("ZZZZ", seed=1)


def test_synthetic_returns_are_planted_factor_returns_plus_specific_noise() -> None:
    synth = prices.synthetic_returns([*UNIVERSE, "SPY"], as_of=AS_OF)
    factors = synth.factor_returns
    assert list(factors.columns) == list(prices.PLANTED_FACTOR_CODES)
    assert len(prices.PLANTED_FACTOR_CODES) == 19
    assert list(synth.exposures.columns) == list(prices.EXPOSURE_CODES)

    loadings = factors.copy()
    loadings["SECTOR_OTHER"] = factors[list(ESTIMATED_SECTOR_CODES)].mean(axis=1)
    common = loadings[list(prices.EXPOSURE_CODES)] @ synth.exposures.T
    rebuilt = common + synth.specific_returns
    np.testing.assert_allclose(rebuilt.to_numpy(), synth.returns.to_numpy(), atol=1e-12)

    # The exposed specific vols are the ones the noise was drawn with.
    ratio = synth.specific_returns.std() / synth.specific_vols
    assert ratio.between(0.85, 1.15).all()
    annual = synth.annual_specific_vols
    assert annual.between(0.08 - 1e-12, 0.30 + 1e-12).all()


def test_universe_exposures_identify_every_planted_factor() -> None:
    synth = prices.synthetic_returns(UNIVERSE, as_of=AS_OF)
    x = synth.exposures.loc[UNIVERSE, list(prices.PLANTED_FACTOR_CODES)].to_numpy()
    assert np.linalg.matrix_rank(x) == 19
    assert (synth.exposures["SECTOR_OTHER"] == 0).all()

    # A plain cross-sectional regression recovers the planted daily returns.
    est, *_ = np.linalg.lstsq(x, synth.returns[UNIVERSE].to_numpy().T, rcond=None)
    corr = np.array(
        [np.corrcoef(est[k], synth.factor_returns.iloc[:, k])[0, 1] for k in range(19)]
    )
    assert np.median(corr) > 0.8
    assert corr.min() > 0.25


def test_default_planted_factor_returns_are_unchanged() -> None:
    # The draws the demo's planted returns have always come from, in order.
    dates = pd.bdate_range(end=AS_OF, periods=300)
    rng = np.random.default_rng(prices.DEFAULT_SEED)
    common = rng.normal(0.0003, 0.009, 300)
    sectors = common[:, None] + rng.normal(0.0, 0.005, (300, len(ESTIMATED_SECTOR_CODES)))
    style_vols = [prices._STYLE_DAILY_VOL[c] for c in prices.STYLE_FACTOR_CODES]
    styles = rng.standard_normal((300, len(prices.STYLE_FACTOR_CODES))) * style_vols
    expected = np.hstack([styles, sectors])
    assert np.array_equal(prices.planted_factor_returns(dates).to_numpy(), expected)
    assert np.array_equal(
        prices.planted_factor_returns(dates, size_liquidity=None).to_numpy(), expected
    )


def test_correlated_size_liquidity_option_plants_a_live_sized_pair_on_raw_exposures() -> None:
    pair = prices.CorrelatedSizeLiquidity()
    assert (pair.correlation, pair.size_vol, pair.liquidity_vol) == (0.9, 0.21, 0.24)
    default = prices.synthetic_returns(UNIVERSE, as_of=AS_OF)
    synth = prices.synthetic_returns(UNIVERSE, as_of=AS_OF, size_liquidity=pair)

    factors = synth.factor_returns
    others = [c for c in prices.PLANTED_FACTOR_CODES if c not in ("SIZE", "LIQUIDITY")]
    assert np.array_equal(factors[others].to_numpy(), default.factor_returns[others].to_numpy())
    assert factors["SIZE"].corr(factors["LIQUIDITY"]) == pytest.approx(0.9, abs=0.03)
    annual = factors[["SIZE", "LIQUIDITY"]].std() * math.sqrt(prices.TRADING_DAYS_PER_YEAR)
    assert annual.to_numpy() == pytest.approx([0.21, 0.24], rel=0.1)
    assert np.array_equal(synth.specific_returns.to_numpy(), default.specific_returns.to_numpy())

    # Planted on the raw (un-neutralized) LIQUIDITY exposures, where
    # live-sized SIZE/LIQUIDITY returns come from; every other exposure is
    # the model's own.
    raw = prices.fixture_exposures(UNIVERSE, neutralize=False)
    assert synth.exposures.equals(raw)
    assert raw["SIZE"].corr(raw["LIQUIDITY"]) < -0.9
    assert default.exposures.equals(prices.fixture_exposures(UNIVERSE))
    assert abs(default.exposures["SIZE"].corr(default.exposures["LIQUIDITY"])) < 0.05
    assert np.array_equal(
        raw.drop(columns="LIQUIDITY").to_numpy(),
        default.exposures.drop(columns="LIQUIDITY").to_numpy(),
    )

    with pytest.raises(ValueError):
        prices.CorrelatedSizeLiquidity(correlation=1.5)
    with pytest.raises(ValueError):
        prices.CorrelatedSizeLiquidity(size_vol=-0.1)


def test_short_history_fixture_symbol_has_fewer_than_60_returns() -> None:
    assert SHORT_HISTORY_FIXTURES and all(n < 60 for n in SHORT_HISTORY_FIXTURES.values())
    symbol, n = next(iter(SHORT_HISTORY_FIXTURES.items()))
    assert fixture_snapshot(symbol, as_of=AS_OF) is not None
    assert symbol not in UNIVERSE
    history = prices.load_price_history([symbol], as_of=AS_OF, source="fixture")
    assert history.observations[symbol] == n < 60
    assert history.returns[symbol].iloc[-n:].notna().all()
    assert history.returns[symbol].iloc[:-n].isna().all()


# --------------------------------------------------------------------------
# Live prices (load_ohlcv patched)


def test_live_prices_come_from_load_ohlcv_on_a_thread_pool(monkeypatch) -> None:
    fake = _fake_ohlcv()
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", fake)
    history = prices.load_price_history(["SPY"], as_of=AS_OF, source="live", window=250)

    assert sorted(fake.calls) == sorted([*UNIVERSE, "SPY"])
    assert fake.threads and all(t.startswith("factor-prices") for t in fake.threads)
    assert len(fake.threads) <= prices.DEFAULT_MAX_WORKERS
    assert history.price_source == "live" and history.illustrative is False
    assert history.fallback_reason is None
    assert set(history.symbol_source.values()) == {"live"}
    assert history.returns.shape == (250, 51)
    assert history.observations["SPY"] == 250

    raw = fake("AAPL", AS_OF)
    expected = raw.set_index("Date")["Close"].pct_change().dropna().tail(250)
    np.testing.assert_allclose(history.returns["AAPL"].to_numpy(), expected.to_numpy())
    assert history.returns.index[-1] == pd.Timestamp(AS_OF)


def test_live_failure_for_one_holding_leaves_it_unpriced_never_synthetic(monkeypatch) -> None:
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _fake_ohlcv(fail={"BADX"}))
    history = prices.load_price_history(["SPY", "BADX"], as_of=AS_OF, source="auto")

    assert history.price_source == "live" and history.illustrative is False
    assert history.symbol_source["BADX"] == "none"
    assert history.observations["BADX"] == 0
    assert history.returns["BADX"].isna().all()
    assert history.unpriced_symbols == ["BADX"]
    assert "fixture" not in history.symbol_source.values()


def test_auto_keeps_live_when_45_of_50_universe_names_have_history(monkeypatch) -> None:
    failing = set(UNIVERSE[:5])
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _fake_ohlcv(fail=failing))
    history = prices.load_price_history(["SPY"], as_of=AS_OF, source="auto")

    assert history.price_source == "live" and history.illustrative is False
    assert history.universe_with_history == 45
    assert {s for s, src in history.symbol_source.items() if src == "none"} == failing
    assert set(history.symbol_source.values()) == {"live", "none"}


def test_auto_falls_back_to_fixture_for_everything_below_45(monkeypatch) -> None:
    # Four failures and two too-short histories: 44 of 50 with enough history.
    fake = _fake_ohlcv(fail=set(UNIVERSE[:4]), short={UNIVERSE[4]: 100, UNIVERSE[5]: 30})
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", fake)
    history = prices.load_price_history(["SPY", "ZZZZ"], as_of=AS_OF, source="auto")

    assert history.price_source == "fixture" and history.illustrative is True
    assert history.requested_source == "auto"
    assert "44 of 50" in history.fallback_reason
    # All or nothing: every column, holdings included, is synthetic.
    assert set(history.symbol_source.values()) == {"fixture"}
    fixture = prices.load_price_history(["SPY", "ZZZZ"], as_of=AS_OF, source="fixture")
    pd.testing.assert_frame_equal(history.returns, fixture.returns)


def _with_seven_day_holding(load, symbol: str = "BTC-USD", days: int = 1200):
    """Wrap a fake load_ohlcv so ``symbol`` trades every calendar day, as crypto does."""

    def wrapped(sym: str, curr_date: str) -> pd.DataFrame:
        if sym != symbol:
            return load(sym, curr_date)
        dates = pd.date_range(end=curr_date, periods=days, freq="D")
        closes = 100.0 * np.cumprod(np.full(days, 1.001))
        return pd.DataFrame({"Date": dates, "Close": closes, "Volume": 1.0e6})

    return wrapped


def test_weekend_trading_holding_does_not_stretch_the_window_or_flip_auto(monkeypatch) -> None:
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _with_seven_day_holding(_fake_ohlcv()))
    history = prices.load_price_history(["BTC-USD"], as_of=AS_OF, source="auto")

    assert history.price_source == "live" and history.illustrative is False
    assert history.fallback_reason is None
    assert history.universe_with_history == 50
    index = history.returns.index
    assert len(index) == prices.DEFAULT_WINDOW
    assert (index.dayofweek < 5).all()
    assert index.equals(pd.bdate_range(end=AS_OF, periods=prices.DEFAULT_WINDOW))
    assert history.observations["BTC-USD"] == prices.DEFAULT_WINDOW
    # Friday-to-Monday holds three daily moves of 0.1%, compounded onto Monday.
    btc = history.returns["BTC-USD"]
    mondays = btc[index.dayofweek == 0]
    np.testing.assert_allclose(mondays.to_numpy(), 1.001**3 - 1.0)
    np.testing.assert_allclose(btc[index.dayofweek != 0].to_numpy(), 0.001)


def test_a_blank_close_leaves_its_returns_missing_not_a_two_day_return(monkeypatch) -> None:
    base = _fake_ohlcv()
    blank_day = pd.Timestamp("2026-11-18")

    def load(symbol: str, curr_date: str) -> pd.DataFrame:
        data = base(symbol, curr_date)
        if symbol == "AAPL":
            data.loc[data["Date"] == blank_day, "Close"] = np.nan
        return data

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", load)
    history = prices.load_price_history([], as_of=AS_OF, source="live", window=250)

    aapl = history.returns["AAPL"]
    next_day = pd.Timestamp("2026-11-19")
    assert np.isnan(aapl[blank_day]) and np.isnan(aapl[next_day])
    assert history.observations["AAPL"] == 248
    assert history.returns.index.equals(pd.bdate_range(end=AS_OF, periods=250))
    raw = base("AAPL", AS_OF).set_index("Date")["Close"].pct_change()
    gap = [blank_day, next_day]
    np.testing.assert_allclose(aapl.drop(gap), raw.reindex(aapl.index).drop(gap))


def test_explicit_live_never_falls_back(monkeypatch) -> None:
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _fake_ohlcv(fail=set(UNIVERSE[:20])))
    history = prices.load_price_history([], as_of=AS_OF, source="live")
    assert history.price_source == "live" and history.illustrative is False
    assert history.universe_with_history == 30
    assert set(history.symbol_source.values()) == {"live", "none"}


def test_live_with_nothing_fetched_is_empty_not_synthetic(monkeypatch) -> None:
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _fake_ohlcv(fail=set(UNIVERSE)))
    history = prices.load_price_history([], as_of=AS_OF, source="live")
    assert history.returns.empty and list(history.returns.columns) == UNIVERSE
    assert set(history.symbol_source.values()) == {"none"}


# --------------------------------------------------------------------------
# Source selection


def test_env_picks_the_source(monkeypatch) -> None:
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")
    assert prices.resolve_price_source() == "fixture"
    # The autouse fixture makes load_ohlcv fail; fixture never calls it.
    assert prices.load_price_history([], as_of=AS_OF).price_source == "fixture"

    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, " LIVE ")
    assert prices.resolve_price_source() == "live"
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "bogus")
    assert prices.resolve_price_source() == "auto"
    monkeypatch.delenv(prices.PRICE_SOURCE_ENV)
    assert prices.resolve_price_source() == "auto"

    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "live")
    assert prices.resolve_price_source("fixture") == "fixture"
    with pytest.raises(ValueError):
        prices.resolve_price_source("yahoo")


def test_env_live_uses_load_ohlcv(monkeypatch) -> None:
    fake = _fake_ohlcv()
    monkeypatch.setattr(stockstats_utils, "load_ohlcv", fake)
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "live")
    history = prices.load_price_history([], as_of=AS_OF, window=60)
    assert history.requested_source == "live" and history.price_source == "live"
    assert len(fake.calls) == 50


def test_window_must_be_sane() -> None:
    with pytest.raises(ValueError):
        prices.load_price_history([], as_of=AS_OF, window=1)
    assert prices.default_min_history(504) == math.ceil(0.75 * 504)


def test_cli_prints_the_same_summary_twice_with_fixture_env(capsys) -> None:
    assert prices.main(["SPY", "NEWIPO", "--as-of", AS_OF]) == 0
    first = capsys.readouterr().out
    assert prices.main(["SPY", "NEWIPO", "--as-of", AS_OF]) == 0
    second = capsys.readouterr().out
    assert first == second
    summary = json.loads(first)
    assert summary["price_source"] == "fixture" and summary["illustrative"] is True
    assert summary["symbols"]["NEWIPO"]["observations"] == SHORT_HISTORY_FIXTURES["NEWIPO"]
    assert summary["dates"] == prices.DEFAULT_WINDOW
