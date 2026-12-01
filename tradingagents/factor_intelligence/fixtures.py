"""Offline fundamental fixtures for deterministic Batch 1 tests and demos."""

from __future__ import annotations

from tradingagents.factor_intelligence.schemas import SecurityFundamentalSnapshot

# Representative point-in-time snapshots (not live quotes).
_FIXTURES: dict[str, dict] = {
    "AAPL": {
        "name": "Apple",
        "sector": "Technology",
        "market_cap": 3.2e12,
        "price": 200.0,
        "book_value_per_share": 4.5,
        "trailing_eps": 6.5,
        "free_cash_flow": 1.0e11,
        "revenue_growth": 0.06,
        "earnings_growth": 0.08,
        "return_on_equity": 1.4,
        "return_on_assets": 0.28,
        "gross_margins": 0.46,
        "debt_to_equity": 1.5,
        "beta": 1.15,
        "trailing_volatility": 0.22,
        "average_dollar_volume": 1.2e10,
        "dividend_yield": 0.005,
        "momentum_12_1": 0.18,
        "momentum_6m": 0.10,
    },
    "MSFT": {
        "name": "Microsoft",
        "sector": "Technology",
        "market_cap": 3.0e12,
        "price": 420.0,
        "book_value_per_share": 35.0,
        "trailing_eps": 12.0,
        "free_cash_flow": 6.5e10,
        "revenue_growth": 0.14,
        "earnings_growth": 0.16,
        "return_on_equity": 0.35,
        "return_on_assets": 0.18,
        "gross_margins": 0.69,
        "debt_to_equity": 0.4,
        "beta": 0.95,
        "trailing_volatility": 0.20,
        "average_dollar_volume": 9.0e9,
        "dividend_yield": 0.008,
        "momentum_12_1": 0.22,
        "momentum_6m": 0.12,
    },
    "AMD": {
        "name": "AMD",
        "sector": "Technology",
        "market_cap": 2.5e11,
        "price": 160.0,
        "book_value_per_share": 35.0,
        "trailing_eps": 2.5,
        "free_cash_flow": 2.0e9,
        "revenue_growth": 0.20,
        "earnings_growth": 0.25,
        "return_on_equity": 0.12,
        "return_on_assets": 0.07,
        "gross_margins": 0.50,
        "debt_to_equity": 0.2,
        "beta": 1.75,
        "trailing_volatility": 0.45,
        "average_dollar_volume": 4.0e9,
        "dividend_yield": 0.0,
        "momentum_12_1": 0.55,
        "momentum_6m": 0.30,
    },
    "NVDA": {
        "name": "NVIDIA",
        "sector": "Technology",
        "market_cap": 3.1e12,
        "price": 120.0,
        "book_value_per_share": 8.0,
        "trailing_eps": 3.0,
        "free_cash_flow": 4.0e10,
        "revenue_growth": 0.80,
        "earnings_growth": 1.20,
        "return_on_equity": 0.90,
        "return_on_assets": 0.50,
        "gross_margins": 0.75,
        "debt_to_equity": 0.25,
        "beta": 1.65,
        "trailing_volatility": 0.48,
        "average_dollar_volume": 2.0e10,
        "dividend_yield": 0.0003,
        "momentum_12_1": 0.70,
        "momentum_6m": 0.35,
    },
    "JPM": {
        "name": "JPMorgan",
        "sector": "Financial Services",
        "market_cap": 5.5e11,
        "price": 200.0,
        "book_value_per_share": 110.0,
        "trailing_eps": 16.0,
        "free_cash_flow": None,
        "revenue_growth": 0.08,
        "earnings_growth": 0.10,
        "return_on_equity": 0.15,
        "return_on_assets": 0.012,
        "gross_margins": None,
        "debt_to_equity": None,
        "beta": 1.10,
        "trailing_volatility": 0.25,
        "average_dollar_volume": 3.0e9,
        "dividend_yield": 0.023,
        "momentum_12_1": 0.15,
        "momentum_6m": 0.08,
    },
    "XOM": {
        "name": "Exxon",
        "sector": "Energy",
        "market_cap": 4.5e11,
        "price": 110.0,
        "book_value_per_share": 55.0,
        "trailing_eps": 9.0,
        "free_cash_flow": 3.5e10,
        "revenue_growth": -0.05,
        "earnings_growth": -0.10,
        "return_on_equity": 0.16,
        "return_on_assets": 0.08,
        "gross_margins": 0.30,
        "debt_to_equity": 0.2,
        "beta": 0.90,
        "trailing_volatility": 0.28,
        "average_dollar_volume": 2.5e9,
        "dividend_yield": 0.035,
        "momentum_12_1": -0.05,
        "momentum_6m": -0.02,
    },
    "NEE": {
        "name": "NextEra",
        "sector": "Utilities",
        "market_cap": 1.5e11,
        "price": 75.0,
        "book_value_per_share": 30.0,
        "trailing_eps": 3.2,
        "free_cash_flow": -2.0e9,
        "revenue_growth": 0.05,
        "earnings_growth": 0.07,
        "return_on_equity": 0.10,
        "return_on_assets": 0.03,
        "gross_margins": 0.55,
        "debt_to_equity": 1.8,
        "beta": 0.55,
        "trailing_volatility": 0.18,
        "average_dollar_volume": 8.0e8,
        "dividend_yield": 0.028,
        "momentum_12_1": 0.04,
        "momentum_6m": 0.02,
    },
    "SPY": {
        "name": "SPDR S&P 500",
        "sector": None,
        "asset_type": "etf",
        "market_cap": 5.0e11,
        "price": 500.0,
        "book_value_per_share": None,
        "trailing_eps": None,
        "revenue_growth": 0.08,
        "earnings_growth": 0.08,
        "return_on_equity": None,
        "return_on_assets": None,
        "gross_margins": None,
        "beta": 1.0,
        "trailing_volatility": 0.16,
        "average_dollar_volume": 3.0e10,
        "dividend_yield": 0.013,
        "momentum_12_1": 0.12,
        "momentum_6m": 0.07,
    },
    "GLD": {
        "name": "SPDR Gold",
        "sector": "Basic Materials",
        "asset_type": "etf",
        "market_cap": 6.0e10,
        "price": 220.0,
        "beta": 0.15,
        "trailing_volatility": 0.14,
        "average_dollar_volume": 1.5e9,
        "dividend_yield": 0.0,
        "momentum_12_1": 0.20,
        "momentum_6m": 0.10,
        "revenue_growth": None,
        "earnings_growth": None,
    },
}

# Fixture fundamentals for the rest of the Batch 2 estimation universe
# (universe.py), one row per name in the column order below. Representative
# round numbers, not live quotes. The nine snapshots above stay as they are.
_UNIVERSE_COLUMNS = (
    "name",
    "sector",
    "market_cap",
    "price",
    "book_value_per_share",
    "trailing_eps",
    "free_cash_flow",
    "revenue_growth",
    "earnings_growth",
    "return_on_equity",
    "return_on_assets",
    "gross_margins",
    "debt_to_equity",
    "beta",
    "trailing_volatility",
    "average_dollar_volume",
    "dividend_yield",
    "momentum_12_1",
    "momentum_6m",
)
_FIN = "Financial Services"
_HC = "Healthcare"
_CC = "Consumer Cyclical"
_CD = "Consumer Defensive"
_IND = "Industrials"
_UTL = "Utilities"
_RE = "Real Estate"
_MAT = "Basic Materials"
_COM = "Communication Services"
# fmt: off
_UNIVERSE_ROWS: dict[str, tuple] = {
    # symbol: (name, sector, mcap, price, bvps, eps, fcf, rev_g, earn_g, roe, roa,
    #          gross_m, d/e, beta, vol, adv, div_y, mom_12_1, mom_6m)
    "AVGO": ("Broadcom", "Technology", 1.0e12, 220.0, 15.0, 2.0, 2.0e10, 0.20, 0.35, 0.15, 0.06, 0.76, 1.0, 1.20, 0.35, 5.0e9, 0.011, 0.60, 0.25),
    "BAC": ("Bank of America", _FIN, 3.3e11, 42.0, 35.0, 3.3, None, 0.04, 0.10, 0.09, 0.008, None, None, 1.30, 0.26, 1.5e9, 0.024, 0.25, 0.08),
    "WFC": ("Wells Fargo", _FIN, 2.4e11, 72.0, 48.0, 5.0, None, 0.02, 0.12, 0.11, 0.010, None, None, 1.15, 0.27, 1.2e9, 0.022, 0.35, 0.12),
    "GS": ("Goldman Sachs", _FIN, 1.8e11, 580.0, 340.0, 40.0, None, 0.12, 0.40, 0.12, 0.008, None, None, 1.35, 0.27, 1.4e9, 0.020, 0.45, 0.15),
    "MS": ("Morgan Stanley", _FIN, 2.1e11, 130.0, 60.0, 7.5, None, 0.14, 0.35, 0.13, 0.010, None, None, 1.30, 0.26, 1.0e9, 0.028, 0.40, 0.14),
    "UNH": ("UnitedHealth", _HC, 4.6e11, 500.0, 100.0, 25.0, 2.0e10, 0.08, 0.05, 0.25, 0.08, 0.24, 0.75, 0.60, 0.22, 2.5e9, 0.016, -0.05, -0.08),
    "JNJ": ("Johnson & Johnson", _HC, 3.8e11, 158.0, 30.0, 6.0, 1.8e10, 0.04, 0.03, 0.20, 0.09, 0.69, 0.45, 0.50, 0.15, 1.2e9, 0.031, 0.02, 0.01),
    "LLY": ("Eli Lilly", _HC, 7.5e11, 820.0, 15.0, 12.0, 5.0e9, 0.36, 1.00, 0.70, 0.12, 0.81, 2.0, 0.40, 0.30, 3.0e9, 0.007, 0.35, 0.05),
    "PFE": ("Pfizer", _HC, 1.5e11, 26.0, 16.0, 1.4, 1.0e10, 0.07, 0.50, 0.08, 0.04, 0.70, 0.75, 0.55, 0.22, 1.0e9, 0.065, -0.10, -0.06),
    "MRK": ("Merck", _HC, 2.5e11, 100.0, 18.0, 7.0, 1.6e10, 0.06, 2.00, 0.35, 0.14, 0.76, 0.85, 0.40, 0.20, 1.2e9, 0.031, -0.15, -0.10),
    "CVX": ("Chevron", "Energy", 2.8e11, 155.0, 85.0, 10.0, 1.8e10, -0.02, -0.15, 0.12, 0.07, 0.40, 0.15, 0.95, 0.24, 1.5e9, 0.042, -0.03, 0.01),
    "COP": ("ConocoPhillips", "Energy", 1.3e11, 105.0, 40.0, 7.8, 1.0e10, 0.00, -0.12, 0.18, 0.09, 0.45, 0.35, 1.05, 0.28, 8.0e8, 0.029, -0.10, -0.05),
    "SLB": ("SLB", "Energy", 6.0e10, 42.0, 15.0, 3.0, 4.0e9, 0.10, 0.12, 0.21, 0.09, 0.20, 0.55, 1.20, 0.33, 6.0e8, 0.026, -0.15, -0.08),
    "EOG": ("EOG Resources", "Energy", 7.0e10, 125.0, 50.0, 11.0, 5.5e9, -0.03, -0.08, 0.22, 0.14, 0.60, 0.15, 1.00, 0.29, 5.0e8, 0.030, 0.02, 0.00),
    "AMZN": ("Amazon", _CC, 2.0e12, 190.0, 27.0, 5.0, 4.0e10, 0.11, 0.80, 0.21, 0.09, 0.48, 0.65, 1.15, 0.30, 9.0e9, 0.0, 0.30, 0.12),
    "WMT": ("Walmart", _CD, 6.5e11, 80.0, 11.0, 2.3, 1.5e10, 0.05, 0.10, 0.20, 0.07, 0.24, 0.65, 0.55, 0.17, 1.6e9, 0.010, 0.55, 0.20),
    "PG": ("Procter & Gamble", _CD, 4.0e11, 168.0, 21.0, 6.5, 1.6e10, 0.02, 0.05, 0.31, 0.12, 0.51, 0.70, 0.40, 0.15, 1.1e9, 0.024, 0.10, 0.03),
    "KO": ("Coca-Cola", _CD, 3.0e11, 70.0, 6.0, 2.5, 1.0e10, 0.03, 0.04, 0.40, 0.11, 0.60, 1.60, 0.45, 0.14, 1.0e9, 0.029, 0.12, 0.05),
    "HD": ("Home Depot", _CC, 3.9e11, 390.0, 6.0, 15.0, 1.6e10, 0.04, -0.02, 1.20, 0.16, 0.33, 10.0, 1.00, 0.20, 1.5e9, 0.023, 0.20, 0.08),
    "CAT": ("Caterpillar", _IND, 1.8e11, 370.0, 40.0, 21.0, 9.0e9, -0.02, 0.05, 0.55, 0.13, 0.35, 2.0, 1.10, 0.27, 1.2e9, 0.015, 0.25, 0.08),
    "HON": ("Honeywell", _IND, 1.4e11, 215.0, 28.0, 9.0, 5.5e9, 0.05, 0.02, 0.32, 0.08, 0.38, 1.6, 1.00, 0.19, 7.0e8, 0.021, 0.08, 0.04),
    "UNP": ("Union Pacific", _IND, 1.4e11, 235.0, 27.0, 11.0, 6.0e9, 0.01, 0.06, 0.40, 0.10, 0.55, 2.0, 1.05, 0.21, 7.0e8, 0.023, 0.05, 0.02),
    "GE": ("GE Aerospace", _IND, 1.9e11, 175.0, 18.0, 4.0, 5.0e9, 0.08, 0.40, 0.20, 0.05, 0.37, 1.0, 1.20, 0.29, 1.3e9, 0.006, 0.80, 0.25),
    "RTX": ("RTX", _IND, 1.6e11, 120.0, 45.0, 3.5, 5.0e9, 0.10, 0.35, 0.08, 0.03, 0.19, 0.70, 0.80, 0.20, 9.0e8, 0.021, 0.40, 0.12),
    "DUK": ("Duke Energy", _UTL, 8.5e10, 110.0, 65.0, 5.5, -3.0e9, 0.04, 0.08, 0.09, 0.02, 0.50, 1.6, 0.45, 0.17, 4.0e8, 0.037, 0.10, 0.04),
    "SO": ("Southern Company", _UTL, 9.5e10, 88.0, 30.0, 3.9, -2.0e9, 0.05, 0.10, 0.13, 0.03, 0.50, 1.9, 0.50, 0.17, 4.0e8, 0.033, 0.18, 0.06),
    "D": ("Dominion Energy", _UTL, 4.6e10, 55.0, 30.0, 2.4, -4.0e9, 0.02, 0.05, 0.08, 0.02, 0.48, 1.5, 0.60, 0.20, 3.0e8, 0.048, 0.05, 0.03),
    "AEP": ("American Electric Power", _UTL, 5.2e10, 98.0, 50.0, 5.4, -2.5e9, 0.04, 0.07, 0.10, 0.03, 0.55, 1.7, 0.50, 0.17, 3.0e8, 0.037, 0.12, 0.05),
    "PLD": ("Prologis", _RE, 1.1e11, 118.0, 58.0, 3.5, 4.0e9, 0.08, 0.10, 0.06, 0.04, 0.75, 0.60, 1.05, 0.26, 5.0e8, 0.032, -0.05, 0.00),
    "AMT": ("American Tower", _RE, 9.5e10, 205.0, 8.0, 3.0, 4.5e9, 0.02, -0.05, 0.25, 0.03, 0.70, 5.0, 0.90, 0.25, 4.0e8, 0.032, -0.08, -0.03),
    "EQIX": ("Equinix", _RE, 8.0e10, 840.0, 145.0, 8.0, 3.0e9, 0.07, 0.03, 0.06, 0.03, 0.49, 1.4, 0.80, 0.24, 6.0e8, 0.020, 0.10, 0.04),
    "SPG": ("Simon Property", _RE, 6.0e10, 170.0, 9.0, 7.0, 3.5e9, 0.05, 0.05, 0.75, 0.07, 0.82, 8.0, 1.40, 0.27, 2.5e8, 0.047, 0.25, 0.08),
    "O": ("Realty Income", _RE, 5.0e10, 56.0, 45.0, 1.0, 3.0e9, 0.25, -0.10, 0.02, 0.01, 0.92, 0.70, 0.85, 0.20, 3.0e8, 0.056, -0.05, -0.01),
    "LIN": ("Linde", _MAT, 2.2e11, 460.0, 85.0, 13.5, 5.0e9, 0.00, 0.10, 0.17, 0.08, 0.48, 0.45, 0.85, 0.18, 7.0e8, 0.012, 0.10, 0.03),
    "SHW": ("Sherwin-Williams", _MAT, 9.0e10, 360.0, 13.0, 10.0, 2.5e9, 0.01, 0.05, 0.65, 0.11, 0.48, 2.5, 1.10, 0.22, 4.5e8, 0.008, 0.20, 0.06),
    "APD": ("Air Products", _MAT, 6.5e10, 290.0, 75.0, 17.0, -2.0e9, -0.02, 0.60, 0.22, 0.10, 0.31, 0.90, 0.85, 0.24, 3.5e8, 0.024, 0.08, 0.05),
    "FCX": ("Freeport-McMoRan", _MAT, 6.0e10, 42.0, 13.0, 1.3, 1.5e9, 0.03, 0.00, 0.10, 0.04, 0.37, 0.40, 1.60, 0.38, 7.0e8, 0.014, -0.15, -0.10),
    "NEM": ("Newmont", _MAT, 5.5e10, 48.0, 25.0, 2.8, 3.0e9, 0.40, 1.50, 0.11, 0.06, 0.40, 0.30, 0.55, 0.33, 6.0e8, 0.021, 0.35, 0.15),
    "GOOGL": ("Alphabet", _COM, 2.2e12, 180.0, 26.0, 8.0, 7.0e10, 0.14, 0.30, 0.32, 0.22, 0.58, 0.10, 1.05, 0.28, 6.0e9, 0.004, 0.25, 0.10),
    "META": ("Meta Platforms", _COM, 1.5e12, 590.0, 72.0, 23.0, 5.0e10, 0.20, 0.50, 0.36, 0.24, 0.81, 0.30, 1.25, 0.33, 9.0e9, 0.003, 0.50, 0.15),
    "NFLX": ("Netflix", _COM, 3.8e11, 880.0, 60.0, 19.0, 7.0e9, 0.15, 0.60, 0.38, 0.17, 0.45, 0.70, 1.30, 0.32, 4.0e9, 0.0, 0.80, 0.30),
    "DIS": ("Walt Disney", _COM, 2.0e11, 110.0, 55.0, 2.7, 8.0e9, 0.04, 0.40, 0.05, 0.03, 0.36, 0.40, 1.15, 0.25, 1.1e9, 0.009, 0.15, 0.10),
    "VZ": ("Verizon", _COM, 1.8e11, 42.0, 23.0, 2.3, 1.9e10, 0.01, -0.05, 0.10, 0.03, 0.59, 1.70, 0.40, 0.18, 9.0e8, 0.064, 0.10, 0.02),
    # Fictional recent listing, not in the universe: its synthetic prices cover
    # only SHORT_HISTORY_FIXTURES[symbol] days (prices.py), for short-history tests.
    "NEWIPO": ("Example Recent IPO (fictional)", "Technology", 1.2e10, 30.0, 8.0, -0.5, -2.0e8, 0.60, None, -0.05, -0.03, 0.60, 0.30, 1.80, 0.60, 3.0e8, 0.0, None, None),
}
# fmt: on
for _symbol, _row in _UNIVERSE_ROWS.items():
    if _symbol in _FIXTURES:
        raise RuntimeError(f"duplicate fixture for {_symbol}")
    _FIXTURES[_symbol] = dict(zip(_UNIVERSE_COLUMNS, _row, strict=True))

# Fixture symbols whose synthetic price history is deliberately short:
# symbol -> number of daily returns it has (fewer than 60).
SHORT_HISTORY_FIXTURES: dict[str, int] = {"NEWIPO": 40}


def fixture_symbols() -> list[str]:
    """Every symbol with fixture fundamentals."""
    return list(_FIXTURES)


def fixture_snapshot(symbol: str, *, as_of: str) -> SecurityFundamentalSnapshot | None:
    raw = _FIXTURES.get(symbol.strip().upper())
    if raw is None:
        return None
    return SecurityFundamentalSnapshot(
        symbol=symbol,
        as_of=as_of,
        source="fixture",
        source_quality=0.85,
        **raw,
    )


def fixture_universe(symbols: list[str], *, as_of: str) -> list[SecurityFundamentalSnapshot]:
    out: list[SecurityFundamentalSnapshot] = []
    for symbol in symbols:
        snap = fixture_snapshot(symbol, as_of=as_of)
        if snap is not None:
            out.append(snap)
    return out


def synthetic_snapshot_from_position(
    symbol: str,
    *,
    as_of: str,
    market_value: float | None = None,
) -> SecurityFundamentalSnapshot:
    """Fallback when no fixture/vendor data exists — low confidence."""
    mv = abs(market_value or 1e9)
    return SecurityFundamentalSnapshot(
        symbol=symbol,
        as_of=as_of,
        sector="Unknown",
        market_cap=max(mv * 50.0, 1e9),
        price=100.0,
        beta=1.0,
        trailing_volatility=0.30,
        average_dollar_volume=max(mv * 0.05, 1e7),
        source="synthetic",
        source_quality=0.35,
    )
