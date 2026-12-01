"""Fixed estimation universe for the Batch 2 risk model.

Fifty liquid U.S. large caps, five in each of the ten estimated sectors. The
cross-sectional regression (docs/portfolio_factor_intelligence.md §9) carries
no intercept: MARKET is a z-scored beta, and the sector dummies supply the
level. Every estimated sector therefore needs names in every daily
cross-section; with ~19 factors on 50 names the regression keeps ~30 degrees
of freedom. ``SECTOR_OTHER`` is not estimated and gets no universe names.

ETFs are never in the universe: they are holdings only.
"""

from __future__ import annotations

# Sector factor code -> the five universe names in that sector. Order is fixed
# so the universe (and anything seeded from it) is reproducible.
UNIVERSE_BY_SECTOR: dict[str, tuple[str, ...]] = {
    "SECTOR_TECHNOLOGY": ("AAPL", "MSFT", "NVDA", "AMD", "AVGO"),
    "SECTOR_FINANCIALS": ("JPM", "BAC", "WFC", "GS", "MS"),
    "SECTOR_HEALTHCARE": ("UNH", "JNJ", "LLY", "PFE", "MRK"),
    "SECTOR_ENERGY": ("XOM", "CVX", "COP", "SLB", "EOG"),
    "SECTOR_CONSUMER": ("AMZN", "WMT", "PG", "KO", "HD"),
    "SECTOR_INDUSTRIALS": ("CAT", "HON", "UNP", "GE", "RTX"),
    "SECTOR_UTILITIES": ("NEE", "DUK", "SO", "D", "AEP"),
    "SECTOR_REAL_ESTATE": ("PLD", "AMT", "EQIX", "SPG", "O"),
    "SECTOR_MATERIALS": ("LIN", "SHW", "APD", "FCX", "NEM"),
    "SECTOR_COMMUNICATION": ("GOOGL", "META", "NFLX", "DIS", "VZ"),
}

# The sector factors the risk model estimates (every one populated above).
ESTIMATED_SECTOR_CODES: tuple[str, ...] = tuple(UNIVERSE_BY_SECTOR)

# The universe in its fixed order.
ESTIMATION_UNIVERSE: tuple[str, ...] = tuple(
    symbol for names in UNIVERSE_BY_SECTOR.values() for symbol in names
)

# Symbol -> sector factor code.
UNIVERSE_SECTOR: dict[str, str] = {
    symbol: sector for sector, names in UNIVERSE_BY_SECTOR.items() for symbol in names
}


def universe_symbols() -> list[str]:
    """The estimation universe, in its fixed order."""
    return list(ESTIMATION_UNIVERSE)


def in_universe(symbol: str) -> bool:
    return symbol.strip().upper() in UNIVERSE_SECTOR
