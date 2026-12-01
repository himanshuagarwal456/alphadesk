"""A book's factor risk against a stored risk-model version (Batch 2, §14).

``model_book`` scores each holding against a stored version: weights,
exposures and how they were obtained, specific risk, daily returns and
residuals, the unmodeled and low-confidence holdings, and the disclosures.
Every portfolio view starts from it, so all agree on which holdings are
modeled and why. ``portfolio_factor_risk`` decomposes the modeled book
(``risk_decomposition.decompose_portfolio_risk``); ``active_risk`` decomposes
it against a benchmark. Nothing computed here is persisted.

Per holding:

- A universe name uses the version's own exposures and stored specific risk.
- Any other name gets its prices from the version's price source, on the
  version's dates (``prices.load_holding_returns``; a failed live fetch means
  no prices, never synthetic ones). Its exposures come from today's (fixture,
  else synthetic) fundamentals standardized with the universe's statistics.
  Its residual each day is its return minus its exposures times that day's
  factor returns, and its specific risk is the EWMA of those residuals with
  the version's parameters, shrunk toward the universe's medians.
- ETFs and holdings without an estimated sector (SPY, GLD, a synthetic
  "Unknown" sector) have no sector factor of their own, and their
  fundamentals (when they have any) sit far outside the equity universe's, so
  z-scoring them gives style exposures that do not describe how they move.
  Instead their exposures come from their own returns
  (``time_series_exposures``): an EWMA-weighted regression on the market's
  common move and the style factor returns. The model has no intercept (the
  sector dummies carry the level), so the market move is the factor return of
  the universe's cap-weighted portfolio (``market_portfolio_exposures``) and a
  market beta of b puts b times the universe's cap weights on the sector
  factors. The rest of their moves is their residual, and they are flagged
  low-confidence.
- A holding with no prices, or fewer residuals than the version's minimum,
  is listed unmodeled with its weight. A holding with no market value is
  listed unmodeled with no weight. Holdings are listed, never hidden.

Weights are market value / NAV with NAV including cash; coverage is by gross
weight over the holdings whose weight is known.

The report also carries, for §29, the modeled holdings' realized volatility
at the same weights on the version's own window (``realized_volatility``:
EWMA at the covariance half-life and over the full window, and the modeled
total over each), and the version's stored backtest report (``backtest``).
Every priced holding's returns are loaded once, from the version's price
source: a universe name's returns only feed its realized volatility, never
its model.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from tradingagents.factor_intelligence import prices
from tradingagents.factor_intelligence.backtest import realized_vs_predicted
from tradingagents.factor_intelligence.covariance import ewma_weights
from tradingagents.factor_intelligence.exposures import _sector_factor_code
from tradingagents.factor_intelligence.factor_returns import (
    FIXED_EXPOSURES_DISCLOSURE,
    UniverseExposures,
    fixture_universe_exposures,
    holding_exposures,
)
from tradingagents.factor_intelligence.fixtures import (
    fixture_snapshot,
    synthetic_snapshot_from_position,
)
from tradingagents.factor_intelligence.risk_decomposition import (
    decompose_portfolio_risk,
    gross_coverage,
    holding_weights,
)
from tradingagents.factor_intelligence.risk_model import StoredRiskModel
from tradingagents.factor_intelligence.schemas import (
    FactorRiskContributionOut,
    HoldingRiskContribution,
    LowConfidenceHolding,
    PortfolioFactorRiskReport,
    RealizedVolatilityOut,
    RiskModelBacktestOut,
    RiskModelVersionSummary,
    SecurityFundamentalSnapshot,
    SpecificRiskContributionOut,
    UnmodeledHolding,
)
from tradingagents.factor_intelligence.specific_risk import (
    estimate_specific_risk,
    shrinkage_targets,
)
from tradingagents.factor_intelligence.universe import ESTIMATED_SECTOR_CODES
from tradingagents.portfolio.schemas import Portfolio

# §30, verbatim.
LIMITATIONS_DISCLOSURES: tuple[str, ...] = (
    "This is an AlphaDesk model, not Barra or Axioma.",
    "Factor definitions may differ from commercial systems.",
    "Results are estimates based on available data.",
    "Missing data and model coverage affect accuracy.",
    "Factor relationships change over time.",
    "Stress tests are scenarios, not forecasts.",
    "Unmodeled risks may be material.",
    "Results are research and decision-support tools, not investment advice.",
)
FUNDAMENTALS_DISCLOSURE = (
    "Exposures come from fixture fundamentals, not live vendor data. A holding "
    "with no fixture gets synthetic placeholder fundamentals and is flagged "
    "low-confidence."
)
ILLUSTRATIVE_DISCLOSURE = (
    "Illustrative: synthetic prices. This risk model was estimated on seeded "
    "synthetic (fixture) prices, not market data, so these numbers show how the "
    "model works, not the real risk of this book. On these prices the model "
    "separates some style factors poorly (LOW_VOLATILITY, MARKET and LIQUIDITY), "
    "so the split of risk among style factors is not reliable."
)
RETURNS_BASED_EXPOSURES_DISCLOSURE = (
    "ETFs and holdings with no estimated sector factor have no fundamentals-based "
    "exposures: their market beta and style exposures are estimated from their "
    "own daily returns against this model's factor returns (exponentially "
    "weighted with the covariance half-life), and the rest of their moves is "
    "their specific risk. These holdings are listed as low-confidence."
)
# Said of an auto request served a fixture version. The version does not
# record why it was built on fixture prices (a failed live fetch under auto, or
# an explicit fixture request), so this does not claim either.
AUTO_FALLBACK_DISCLOSURE = (
    "This date's risk model was estimated on fixture prices, not live market "
    "prices. Request price_source=live to estimate it on live prices."
)

REALIZED_VOLATILITY_DISCLOSURE = (
    "Realized volatility is historical, not a forecast: the modeled holdings at "
    "today's weights (cash at zero return), on the risk model's own window of "
    "daily returns from its price source, exponentially weighted with the "
    "covariance half-life and over the full window. It covers modeled holdings "
    "only: unmodeled holdings are left out of it as they are of the modeled total."
)

NO_PRICES = "no prices"
NO_MARKET_VALUE = "no market value"
SYNTHETIC_FUNDAMENTALS = "synthetic fundamentals"
SECTOR_NOT_ESTIMATED = "sector factor not estimated"
LOW_CONFIDENCE_THRESHOLD = 0.5
LOW_SPECIFIC_CONFIDENCE = f"specific-risk confidence below {LOW_CONFIDENCE_THRESHOLD}"

# How a modeled holding's exposures were obtained.
EXPOSURES_FROM_MODEL = "model"  # a universe name: the version's own exposures
EXPOSURES_FROM_FUNDAMENTALS = "fundamentals"  # standardized with the universe's statistics
EXPOSURES_FROM_RETURNS = "returns"  # time_series_exposures


class BookNotWeightableError(ValueError):
    """The book's NAV (priced positions plus cash) is not positive, so its
    holdings have no weights to decompose."""


def short_history_reason(min_observations: int) -> str:
    return f"fewer than {int(min_observations)} observations"


@dataclass(frozen=True)
class _Holding:
    symbol: str
    market_value: float | None
    asset_type: str


@dataclass(frozen=True)
class ModeledHolding:
    """A holding the model can use: its exposures, specific risk and how they
    were obtained."""

    symbol: str
    weight: float
    exposures: np.ndarray  # over the covariance's factor codes
    specific_variance: float
    specific_volatility: float
    confidence: float
    observation_count: int
    in_universe: bool
    snapshot: SecurityFundamentalSnapshot
    sector_estimated: bool
    exposure_method: str


@dataclass(frozen=True)
class ModeledBook:
    """A book scored against a stored risk version (``model_book``): which
    holdings are modeled, with what, and which are not and why.

    Every portfolio view (factor risk, active risk, attribution, stress,
    drill-down) starts from this, so they all agree on the modeled holdings.
    Variances are annualized; returns and residuals are daily, on the
    version's dates.
    """

    model: StoredRiskModel
    universe: UniverseExposures
    as_of: str
    nav: float
    cash_weight: float
    weights: dict[str, float]  # every priced holding: market value / NAV
    factor_codes: list[str]  # the covariance's
    covariance: np.ndarray  # annualized, over factor_codes
    modeled: list[ModeledHolding]  # in symbol order
    unmodeled: list[UnmodeledHolding]  # in symbol order
    low_confidence: list[LowConfidenceHolding]
    disclosures: list[str]
    # Every priced holding's daily returns on the version's dates (None for a
    # book with no priced holding), and each modeled holding's residual: its
    # return minus its exposures times that day's factor returns.
    returns: pd.DataFrame | None
    residuals: pd.DataFrame

    @property
    def symbols(self) -> list[str]:
        return [m.symbol for m in self.modeled]

    def exposure_frame(self) -> pd.DataFrame:
        """Modeled holdings x factor codes."""
        return pd.DataFrame(
            np.array([m.exposures for m in self.modeled]).reshape(
                len(self.modeled), len(self.factor_codes)
            ),
            index=self.symbols,
            columns=self.factor_codes,
        )

    def exposures_by_method(self) -> dict[str, list[str]]:
        """Exposure method -> the modeled holdings whose exposures it gave."""
        out: dict[str, list[str]] = {}
        for m in self.modeled:
            out.setdefault(m.exposure_method, []).append(m.symbol)
        return out

    @property
    def unmodeled_weights(self) -> list[float]:
        return [u.weight for u in self.unmodeled if u.weight is not None]

    @property
    def coverage(self) -> float:
        """Σ|w| of modeled holdings over Σ|w| of holdings with a known weight."""
        return gross_coverage([m.weight for m in self.modeled], self.unmodeled_weights)

    def decompose(self):
        """``decompose_portfolio_risk`` of the modeled holdings at their weights."""
        return decompose_portfolio_risk(
            [m.weight for m in self.modeled],
            self.exposure_frame().to_numpy(dtype=float),
            self.covariance,
            [m.specific_variance for m in self.modeled],
            factor_ids=self.factor_codes,
            security_ids=self.symbols,
            unmodeled_weights=self.unmodeled_weights,
        )


def _holdings(portfolio: Portfolio) -> list[_Holding]:
    """Open positions, one per symbol (lots summed), in symbol order."""
    values: dict[str, list[float | None]] = {}
    asset: dict[str, str] = {}
    for pos in portfolio.open_positions:
        values.setdefault(pos.symbol, []).append(pos.market_value)
        asset.setdefault(pos.symbol, (pos.asset_type or "stock").lower())
    out = []
    for symbol in sorted(values):
        mvs = values[symbol]
        known = all(v is not None and math.isfinite(v) for v in mvs)
        out.append(_Holding(symbol, float(sum(mvs)) if known else None, asset[symbol]))
    return out


def holding_snapshot(
    symbol: str, *, as_of: str, market_value: float | None, asset_type: str = "stock"
) -> SecurityFundamentalSnapshot:
    """Fixture fundamentals for ``symbol``, else synthetic placeholders."""
    snap = fixture_snapshot(symbol, as_of=as_of)
    if snap is None:
        snap = synthetic_snapshot_from_position(symbol, as_of=as_of, market_value=market_value)
        if asset_type == "etf":
            snap = snap.model_copy(update={"asset_type": "etf"})
    return snap


def has_estimated_sector(snapshot: SecurityFundamentalSnapshot) -> bool:
    """False for ETFs and for a sector the model has no factor return for."""
    if (snapshot.asset_type or "").lower() == "etf":
        return False
    return _sector_factor_code(snapshot.sector) in ESTIMATED_SECTOR_CODES


def residuals_against_factor_returns(
    returns: pd.DataFrame, exposures: pd.DataFrame, factor_returns: pd.DataFrame
) -> pd.DataFrame:
    """Each holding's daily return minus its exposures times that day's factor
    returns (dates x symbols). Only factors the holding is exposed to count; a
    day missing one of those factor returns (a skipped day) has no residual."""
    out = {}
    for symbol in returns.columns:
        x = exposures.loc[symbol]
        used = [c for c in x.index if x[c] != 0]
        F = factor_returns.reindex(columns=used).to_numpy(dtype=float)
        fitted = F @ x[used].to_numpy(dtype=float) if used else np.zeros(len(returns))
        out[symbol] = returns[symbol].to_numpy(dtype=float) - fitted
    return pd.DataFrame(out, index=returns.index, columns=list(returns.columns))


def universe_cap_weights(universe: UniverseExposures) -> np.ndarray:
    """The universe's market caps as weights summing to 1, in universe order.
    A name without a usable (finite, positive) market cap gets no weight."""
    caps = np.asarray(universe.market_caps, dtype=float)
    usable = np.isfinite(caps) & (caps > 0)
    if not usable.any():
        raise ValueError("no universe name has a usable market cap")
    w = np.where(usable, caps, 0.0)
    return w / w.sum()


def market_portfolio_exposures(universe: UniverseExposures, codes: list[str]) -> np.ndarray:
    """The exposures (over ``codes``) of the universe's cap-weighted portfolio.

    Its sector entries are the sectors' cap shares (they sum to 1) and its
    style entries the cap-weighted mean z-scores, so its factor return each
    day, ``F_t @ m``, is the common market move the model explains. A name
    without a usable market cap gets no weight.
    """
    w = universe_cap_weights(universe)
    frame = universe.frame().reindex(columns=codes).fillna(0.0)
    return w @ frame.to_numpy(dtype=float)


def time_series_exposures(
    returns: np.ndarray | pd.Series,
    factor_returns: pd.DataFrame,
    market: np.ndarray,
    *,
    half_life: float,
    min_observations: int,
) -> tuple[np.ndarray | None, int]:
    """Exposures (over ``factor_returns``' columns) of one holding, estimated
    from its own daily returns, and the number of days used.

    Weighted least squares, no intercept, of the holding's return on the market
    move ``F_t @ market`` and on each style (non-sector) factor return, with
    EWMA weights of ``half_life`` days counted back from the window's last day.
    A market beta b becomes ``b * market``; a style coefficient lands on its
    factor. So the exposure vector's fitted return ``x @ F_t`` is exactly the
    regression's, and the residual is what the regression leaves.

    Days where the holding's return or any factor return is missing are left
    out. With fewer than ``min_observations`` usable days (or no factor
    columns) there is no estimate: ``(None, days)``.
    """
    codes = [str(c) for c in factor_returns.columns]
    m = np.asarray(market, dtype=float)
    if m.shape != (len(codes),):
        raise ValueError(f"market has shape {m.shape}, expected ({len(codes)},)")
    F = factor_returns.to_numpy(dtype=float)
    r = np.asarray(returns, dtype=float).reshape(-1)
    if r.shape[0] != F.shape[0]:
        raise ValueError(f"{r.shape[0]} returns for {F.shape[0]} days of factor returns")
    style = [k for k, c in enumerate(codes) if not c.startswith("SECTOR_")]
    ok = np.isfinite(r) & np.isfinite(F).all(axis=1)
    n = int(ok.sum())
    if n < int(min_observations) or not codes:
        return None, n
    Z = np.column_stack([F[ok] @ m, F[ok][:, style]])
    w = np.sqrt(ewma_weights(len(r), half_life)[ok])
    coef, *_ = np.linalg.lstsq(Z * w[:, None], r[ok] * w, rcond=None)
    x = coef[0] * m
    x[style] += coef[1:]
    return x, n


def _universe_targets(specific_risk: pd.DataFrame, annualization: int):
    """The universe's shrinkage targets (daily), from its stored estimates."""
    raw, sectors = {}, {}
    for symbol, row in specific_risk.iterrows():
        ewma = row.get("ewma_variance")
        if row.get("status") == "estimated" and ewma is not None and math.isfinite(ewma):
            raw[symbol] = float(ewma) / annualization
            sectors[symbol] = row.get("sector")
    return shrinkage_targets(raw, sectors)


def _version_summary(model: StoredRiskModel) -> RiskModelVersionSummary:
    v = model.version
    return RiskModelVersionSummary(
        id=v.id or "",
        name=v.name,
        version=v.version,
        methodology_version=v.methodology_version,
        effective_date=v.effective_date,
        data_cutoff=v.data_cutoff,
        status=v.status,
        parameters=v.estimation_parameters,
    )


def universe_holding(
    model: StoredRiskModel,
    universe: UniverseExposures,
    symbol: str,
    weight: float,
    snapshot: SecurityFundamentalSnapshot,
) -> ModeledHolding | int:
    """A universe name modeled with the version's own exposures and stored
    specific risk, or, when the version has no estimate for it, its
    observation count (0 when it has no row)."""
    row = model.specific_risk.loc[symbol] if symbol in model.specific_risk.index else None
    obs = int(row["observation_count"]) if row is not None else 0
    if row is None or row["status"] != "estimated":
        return obs
    codes = [str(c) for c in model.covariance.columns]
    return ModeledHolding(
        symbol=symbol,
        weight=weight,
        exposures=universe.frame().loc[symbol].reindex(codes).fillna(0.0).to_numpy(),
        specific_variance=float(row["specific_variance"]),
        specific_volatility=float(row["specific_volatility"]),
        confidence=float(row["confidence"]),
        observation_count=obs,
        in_universe=True,
        snapshot=snapshot,
        sector_estimated=True,
        exposure_method=EXPOSURES_FROM_MODEL,
    )


def unmodeled_holding(
    model: StoredRiskModel, symbol: str, weight: float | None, observations: int,
    detail: str | None = None,
) -> UnmodeledHolding:
    """A priced holding the model cannot use: no prices, or too short a history."""
    min_obs = int(model.version.estimation_parameters["specific_min_observations"])
    if observations <= 0:
        reason, text = NO_PRICES, detail or f"no {model.price_source} prices in the window"
    else:
        reason = short_history_reason(min_obs)
        text = detail or f"{observations} daily residuals; at least {min_obs} needed"
    return UnmodeledHolding(symbol=symbol, weight=weight, reason=reason, detail=text)


def low_confidence_reasons(m: ModeledHolding) -> list[LowConfidenceHolding]:
    """Why a modeled holding's numbers deserve less trust, if they do."""
    out: list[LowConfidenceHolding] = []
    if m.snapshot.source == "synthetic":
        out.append(
            LowConfidenceHolding(
                symbol=m.symbol,
                reason=SYNTHETIC_FUNDAMENTALS,
                detail=(
                    "no fixture fundamentals; its exposures use placeholder values"
                    if m.exposure_method == EXPOSURES_FROM_FUNDAMENTALS
                    else "no fixture fundamentals, so its sector is unknown; its "
                    "exposures are estimated from its returns instead"
                ),
            )
        )
    if not m.sector_estimated:
        if (m.snapshot.asset_type or "").lower() == "etf":
            what = "an ETF"
        else:
            what = f"sector {m.snapshot.sector or 'unknown'} has no estimated factor"
        out.append(
            LowConfidenceHolding(
                symbol=m.symbol,
                reason=SECTOR_NOT_ESTIMATED,
                detail=(
                    f"{what}: no sector factor of its own. Its market beta "
                    "(carried by the sector factors at the universe's cap "
                    "weights) and style exposures are estimated from its "
                    "returns, and the rest of its moves is its specific risk"
                ),
            )
        )
    if m.confidence < LOW_CONFIDENCE_THRESHOLD:
        out.append(
            LowConfidenceHolding(
                symbol=m.symbol,
                reason=LOW_SPECIFIC_CONFIDENCE,
                detail=f"confidence {m.confidence:.2f} from {m.observation_count} observations",
            )
        )
    return out


def model_book(
    portfolio: Portfolio,
    model: StoredRiskModel,
    *,
    requested_source: str | None = None,
    universe: UniverseExposures | None = None,
    load_returns: Callable[..., prices.HoldingReturns] | None = None,
) -> ModeledBook:
    """Score ``portfolio``'s holdings against the stored risk version ``model``:
    weights, exposures (and how they were obtained), specific risk, daily
    returns and residuals, the unmodeled and low-confidence holdings, and the
    disclosures every view of the book carries.

    Raises ``BookNotWeightableError`` when the book's NAV (priced positions
    plus cash) is not positive, since weights are then undefined.
    """
    version = model.version
    params = version.estimation_parameters
    as_of = version.effective_date
    annualization = int(params["annualization"])
    min_obs = int(params["specific_min_observations"])
    universe = universe or fixture_universe_exposures(as_of=as_of)
    load_returns = load_returns or prices.load_holding_returns

    cov_codes = [str(c) for c in model.covariance.columns]
    cov = model.covariance.to_numpy(dtype=float)

    holdings = _holdings(portfolio)
    priced = [h for h in holdings if h.market_value is not None]
    nav = float(sum(h.market_value for h in priced) + portfolio.cash)
    if not nav > 0:
        raise BookNotWeightableError(
            f"the book's NAV (priced positions plus cash) is {nav:,.2f}; it must be "
            "positive to weight holdings"
        )
    weights = dict(
        zip(
            [h.symbol for h in priced],
            holding_weights([h.market_value for h in priced], cash=portfolio.cash),
            strict=True,
        )
    )

    unmodeled: list[UnmodeledHolding] = [
        UnmodeledHolding(
            symbol=h.symbol,
            weight=None,
            reason=NO_MARKET_VALUE,
            detail="no current price, so its weight is unknown and it is left out of coverage",
        )
        for h in holdings
        if h.market_value is None
    ]
    modeled: list[ModeledHolding] = []

    def leave_out(symbol: str, observations: int) -> None:
        unmodeled.append(unmodeled_holding(model, symbol, weights[symbol], observations))

    snapshots = {
        h.symbol: holding_snapshot(
            h.symbol, as_of=as_of, market_value=h.market_value, asset_type=h.asset_type
        )
        for h in priced
    }

    # Universe names: the version's own exposures and specific risk.
    outside: list[str] = []
    for h in priced:
        if h.symbol not in universe.symbols:
            outside.append(h.symbol)
            continue
        got = universe_holding(model, universe, h.symbol, weights[h.symbol], snapshots[h.symbol])
        if isinstance(got, ModeledHolding):
            modeled.append(got)
        else:
            leave_out(h.symbol, got)

    # Every priced holding's returns on the version's dates, from its source:
    # a universe name's only feed realized volatility and its residuals.
    dates = [str(d) for d in model.factor_returns.index]
    returns = (
        load_returns(
            [h.symbol for h in priced],
            dates=dates,
            price_source=model.price_source,
            as_of=as_of,
        )
        if priced
        else None
    )
    factor_returns = model.factor_returns.reindex(columns=cov_codes)

    # Everything else: prices from the version's source, residuals against its
    # factor returns, specific risk with its parameters.
    if outside:
        exposures = holding_exposures([snapshots[s] for s in outside], universe)
        exposures = exposures.reindex(columns=cov_codes).fillna(0.0)
        estimated_sector = {s: has_estimated_sector(snapshots[s]) for s in outside}
        frame = returns.returns.reindex(columns=outside)
        frame.index = model.factor_returns.index
        too_short: dict[str, int] = {}
        if not all(estimated_sector.values()):
            market = market_portfolio_exposures(universe, cov_codes)
            for s in outside:
                if estimated_sector[s]:
                    continue
                x, used_days = time_series_exposures(
                    frame[s],
                    factor_returns,
                    market,
                    half_life=float(params["covariance_half_life_days"]),
                    min_observations=min_obs,
                )
                if x is None:
                    too_short[s] = used_days
                    x = np.zeros(len(cov_codes))
                exposures.loc[s] = x
        residuals = residuals_against_factor_returns(frame, exposures, factor_returns)
        specific = estimate_specific_risk(
            residuals,
            {
                s: (_sector_factor_code(snapshots[s].sector) if estimated_sector[s] else None)
                for s in outside
            },
            leverage=None,
            half_life=float(params["specific_half_life_days"]),
            min_observations=min_obs,
            full_confidence_observations=int(params["specific_full_confidence_observations"]),
            annualization=annualization,
            targets=_universe_targets(model.specific_risk, annualization),
        )
        for s in outside:
            est = specific.get(s)
            if returns.observations.get(s, 0) == 0:
                leave_out(s, 0)
                continue
            if s in too_short:
                leave_out(s, too_short[s])
                continue
            if est is None or not est.estimated:
                leave_out(s, est.observation_count if est else 0)
                continue
            modeled.append(
                ModeledHolding(
                    symbol=s,
                    weight=weights[s],
                    exposures=exposures.loc[s].to_numpy(dtype=float),
                    specific_variance=float(est.specific_variance),
                    specific_volatility=float(est.specific_volatility),
                    confidence=float(est.confidence),
                    observation_count=est.observation_count,
                    in_universe=False,
                    snapshot=snapshots[s],
                    sector_estimated=estimated_sector[s],
                    exposure_method=(
                        EXPOSURES_FROM_FUNDAMENTALS
                        if estimated_sector[s]
                        else EXPOSURES_FROM_RETURNS
                    ),
                )
            )

    modeled.sort(key=lambda m: m.symbol)
    unmodeled.sort(key=lambda u: u.symbol)
    low_confidence = [r for m in modeled for r in low_confidence_reasons(m)]

    disclosures = list(LIMITATIONS_DISCLOSURES)
    disclosures.append(FIXED_EXPOSURES_DISCLOSURE)
    disclosures.append(FUNDAMENTALS_DISCLOSURE)
    if any(m.exposure_method == EXPOSURES_FROM_RETURNS for m in modeled):
        disclosures.append(RETURNS_BASED_EXPOSURES_DISCLOSURE)
    if model.illustrative:
        disclosures.append(ILLUSTRATIVE_DISCLOSURE)
        if requested_source == "auto":
            disclosures.append(AUTO_FALLBACK_DISCLOSURE)

    symbols = [m.symbol for m in modeled]
    if returns is not None and symbols:
        frame = returns.returns.reindex(columns=symbols)
        frame.index = model.factor_returns.index
        held = pd.DataFrame(
            np.array([m.exposures for m in modeled]), index=symbols, columns=cov_codes
        )
        all_residuals = residuals_against_factor_returns(frame, held, factor_returns)
    else:
        all_residuals = pd.DataFrame(index=model.factor_returns.index, columns=symbols, dtype=float)

    return ModeledBook(
        model=model,
        universe=universe,
        as_of=as_of,
        nav=nav,
        cash_weight=float(portfolio.cash / nav),
        weights=weights,
        factor_codes=cov_codes,
        covariance=cov,
        modeled=modeled,
        unmodeled=unmodeled,
        low_confidence=low_confidence,
        disclosures=disclosures,
        returns=returns.returns if returns is not None else None,
        residuals=all_residuals,
    )


def factor_names(model: StoredRiskModel, code: str) -> tuple[str, str]:
    """A factor code's (id, name) in the version, falling back to the code."""
    definition = next((f for f in model.version.factor_definitions if f.code == code), None)
    if definition is None:
        return code, code
    return definition.id or code, definition.name


def portfolio_factor_risk(
    portfolio: Portfolio,
    model: StoredRiskModel,
    *,
    workspace_id: str,
    portfolio_id: str,
    requested_source: str | None = None,
    universe: UniverseExposures | None = None,
    load_returns: Callable[..., prices.HoldingReturns] | None = None,
) -> PortfolioFactorRiskReport:
    """Decompose ``portfolio``'s risk with the stored risk version ``model``.

    Raises ``BookNotWeightableError`` when the book's NAV (priced positions
    plus cash) is not positive, since weights are then undefined.
    """
    book = model_book(
        portfolio,
        model,
        requested_source=requested_source,
        universe=universe,
        load_returns=load_returns,
    )
    params = model.version.estimation_parameters
    decomposition = book.decompose()
    by_symbol = {m.symbol: m for m in book.modeled}
    stored_backtest = (model.validation_report or {}).get("backtest")
    return PortfolioFactorRiskReport(
        portfolio_id=portfolio_id,
        workspace_id=workspace_id,
        effective_date=book.as_of,
        model_version=_version_summary(model),
        price_source=model.price_source,
        illustrative=model.illustrative,
        nav=book.nav,
        cash_weight=book.cash_weight,
        total_variance=decomposition.total_variance,
        total_volatility=decomposition.total_volatility,
        factor_variance=decomposition.factor_variance,
        specific_variance=decomposition.specific_variance,
        factor_variance_share=decomposition.factor_share,
        specific_variance_share=decomposition.specific_share,
        coverage=decomposition.coverage,
        reconciliation_residual=decomposition.reconciliation_residual,
        reconciliation_tolerance=decomposition.reconciliation_tolerance,
        reconciled=decomposition.reconciled,
        factor_contributions=[
            FactorRiskContributionOut(
                factor_id=factor_names(model, c.factor_id)[0],
                factor_code=c.factor_id,
                factor_name=factor_names(model, c.factor_id)[1],
                exposure=c.exposure,
                marginal_risk=c.marginal_risk,
                component_risk=c.component_risk,
                percentage_of_total_risk=c.percentage_of_total_risk,
            )
            for c in decomposition.factor_contributions
        ],
        specific_contribution=SpecificRiskContributionOut(
            variance=decomposition.specific_contribution.variance,
            component_risk=decomposition.specific_contribution.component_risk,
            percentage_of_total_risk=decomposition.specific_contribution.percentage_of_total_risk,
        ),
        holding_contributions=[
            HoldingRiskContribution(
                symbol=c.security_id,
                portfolio_weight=c.portfolio_weight,
                marginal_risk=c.marginal_risk,
                component_risk=c.component_risk,
                percentage_of_total_risk=c.percentage_of_total_risk,
                specific_volatility=by_symbol[c.security_id].specific_volatility,
                specific_risk_confidence=by_symbol[c.security_id].confidence,
                observation_count=by_symbol[c.security_id].observation_count,
                in_estimation_universe=by_symbol[c.security_id].in_universe,
                fundamentals_source=by_symbol[c.security_id].snapshot.source,
                exposure_method=by_symbol[c.security_id].exposure_method,
            )
            for c in decomposition.holding_contributions
        ],
        unmodeled=book.unmodeled,
        low_confidence=book.low_confidence,
        disclosures=book.disclosures,
        realized_volatility=_realized_volatility(
            book.modeled,
            book.covariance,
            book.returns,
            index=model.factor_returns.index,
            modeled_volatility=decomposition.total_volatility,
            half_life=float(params["covariance_half_life_days"]),
            annualization=int(params["annualization"]),
            min_observations=int(params["specific_min_observations"]),
        ),
        backtest=(
            RiskModelBacktestOut.model_validate(stored_backtest)
            if stored_backtest is not None
            else None
        ),
    )


def _realized_volatility(
    modeled: list[ModeledHolding],
    cov: np.ndarray,
    returns: pd.DataFrame | None,
    *,
    index: pd.Index,
    modeled_volatility: float,
    half_life: float,
    annualization: int,
    min_observations: int,
) -> RealizedVolatilityOut:
    """The modeled holdings' realized volatility at their weights (§29), on the
    days every one of them has a return; no number below ``min_observations``
    such days."""
    symbols = [m.symbol for m in modeled]

    def unavailable(days: int, detail: str) -> RealizedVolatilityOut:
        return RealizedVolatilityOut(
            ewma_volatility=None,
            full_window_volatility=None,
            half_life_days=half_life,
            days_used=days,
            modeled_volatility=modeled_volatility,
            ratio=None,
            full_window_ratio=None,
            symbols=symbols,
            disclosure=REALIZED_VOLATILITY_DISCLOSURE,
            detail=detail,
        )

    if not modeled or returns is None:
        return unavailable(0, "no modeled holdings")
    frame = returns.reindex(columns=symbols)
    frame.index = [str(d) for d in index]
    days = int(frame.notna().all(axis=1).sum())
    if days < min_observations:
        return unavailable(
            days,
            f"{days} days on which every modeled holding has a return; "
            f"at least {min_observations} needed",
        )
    try:
        result = realized_vs_predicted(
            [m.weight for m in modeled],
            np.array([m.exposures for m in modeled]),
            cov,
            [m.specific_variance for m in modeled],
            frame,
            half_life=half_life,
            annualization=annualization,
        )
    except ValueError as exc:  # informational: never takes the risk view down
        return unavailable(days, str(exc))

    def over(realized: float) -> float | None:
        return modeled_volatility / realized if realized > 0 else None

    return RealizedVolatilityOut(
        ewma_volatility=result.realized_volatility_ewma,
        full_window_volatility=result.realized_volatility_full,
        half_life_days=half_life,
        days_used=result.days_used,
        first_date=result.first_date,
        last_date=result.last_date,
        modeled_volatility=modeled_volatility,
        ratio=over(result.realized_volatility_ewma),
        full_window_ratio=over(result.realized_volatility_full),
        symbols=symbols,
        disclosure=REALIZED_VOLATILITY_DISCLOSURE,
    )
