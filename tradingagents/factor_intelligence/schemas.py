"""Factor Intelligence domain models (Batch 1)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256

from pydantic import BaseModel, Field, model_validator


def _stable_id(prefix: str, *parts: str) -> str:
    digest = sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


class FactorCategory(str, Enum):
    MARKET = "market"
    STYLE = "style"
    SECTOR = "sector"
    INDUSTRY = "industry"
    COUNTRY = "country"
    CURRENCY = "currency"
    MACRO = "macro"


class ExposureType(str, Enum):
    CONTINUOUS = "continuous"
    CATEGORICAL = "categorical"
    BINARY = "binary"


class ModelStatus(str, Enum):
    BUILDING = "building"
    VALIDATING = "validating"
    ACTIVE = "active"
    FAILED = "failed"
    ARCHIVED = "archived"


class FactorDefinition(BaseModel):
    id: str | None = None
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    category: FactorCategory
    description: str = ""
    exposure_type: ExposureType = ExposureType.CONTINUOUS
    unit: str = "zscore"
    status: str = "active"
    schema_version: int = 1

    @model_validator(mode="after")
    def _assign_id(self) -> FactorDefinition:
        self.code = self.code.strip().upper().replace(" ", "_")
        if self.id is None:
            self.id = _stable_id("fdef", self.code)
        return self


class FactorModelVersion(BaseModel):
    id: str | None = None
    name: str = "alphadesk-us-equity-v1"
    version: str = "1.0.0"
    universe: str = "us_equity_etf"
    effective_date: str
    methodology_version: str = "factor-intelligence-batch1"
    data_cutoff: str
    factor_definitions: list[FactorDefinition] = Field(default_factory=list)
    estimation_parameters: dict = Field(default_factory=dict)
    status: ModelStatus = ModelStatus.ACTIVE
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    schema_version: int = 1

    @model_validator(mode="after")
    def _assign_id(self) -> FactorModelVersion:
        if self.id is None:
            self.id = _stable_id(
                "fmver",
                self.name,
                self.version,
                self.effective_date,
                self.methodology_version,
            )
        return self


class SecurityFundamentalSnapshot(BaseModel):
    """Point-in-time security inputs for characteristic calculation.

    Callers supply these values (from vendors, fixtures, or SEC facts). The
    factor engines never invent fundamentals.
    """

    symbol: str
    as_of: str
    name: str | None = None
    sector: str | None = None
    industry: str | None = None
    asset_type: str = "stock"
    market_cap: float | None = None
    price: float | None = None
    book_value_per_share: float | None = None
    trailing_eps: float | None = None
    free_cash_flow: float | None = None
    shares_outstanding: float | None = None
    revenue_growth: float | None = None
    earnings_growth: float | None = None
    return_on_equity: float | None = None
    return_on_assets: float | None = None
    gross_margins: float | None = None
    debt_to_equity: float | None = None
    debt_to_assets: float | None = None
    beta: float | None = None
    trailing_volatility: float | None = None
    average_dollar_volume: float | None = None
    dividend_yield: float | None = None
    momentum_12_1: float | None = None
    momentum_6m: float | None = None
    source: str = "fixture"
    source_quality: float = Field(default=0.8, ge=0, le=1)
    schema_version: int = 1

    @model_validator(mode="after")
    def _normalize(self) -> SecurityFundamentalSnapshot:
        self.symbol = self.symbol.strip().upper()
        return self


class SecurityCharacteristic(BaseModel):
    model_version_id: str
    effective_date: str
    symbol: str
    descriptor_code: str
    raw_value: float | None = None
    source_quality: float = 1.0
    schema_version: int = 1


class SecurityFactorExposure(BaseModel):
    model_version_id: str
    effective_date: str
    security_id: str
    symbol: str
    factor_id: str
    factor_code: str
    raw_value: float | None = None
    normalized_exposure: float = 0.0
    confidence: float = Field(default=1.0, ge=0, le=1)
    source_quality: float = Field(default=1.0, ge=0, le=1)
    schema_version: int = 1


class PortfolioFactorExposure(BaseModel):
    portfolio_id: str
    workspace_id: str
    model_version_id: str
    effective_date: str
    factor_id: str
    factor_code: str
    factor_name: str
    category: FactorCategory
    portfolio_exposure: float
    benchmark_exposure: float | None = None
    active_exposure: float | None = None
    coverage: float = Field(default=1.0, ge=0, le=1)
    contributing_symbols: list[str] = Field(default_factory=list)
    schema_version: int = 1


class PortfolioFactorExposureReport(BaseModel):
    """API response for portfolio factor exposures."""

    portfolio_id: str
    workspace_id: str
    model_version: FactorModelVersion
    effective_date: str
    coverage: float
    unmodeled_symbols: list[str] = Field(default_factory=list)
    exposures: list[PortfolioFactorExposure] = Field(default_factory=list)
    security_exposures: list[SecurityFactorExposure] = Field(default_factory=list)
    methodology_note: str = (
        "AlphaDesk open multi-factor model (Batch 1 exposures). "
        "Not equivalent to proprietary Barra/Axioma systems."
    )


# --------------------------------------------------------------------------
# Batch 2: portfolio factor risk (§14), served by
# GET /v1/portfolios/current/factor-risk. Variances, volatilities and
# contributions are annualized.


class RiskModelVersionSummary(BaseModel):
    """The risk-model version a factor-risk report was computed with."""

    id: str
    name: str
    version: str
    methodology_version: str
    effective_date: str
    data_cutoff: str
    status: ModelStatus
    parameters: dict = Field(default_factory=dict)


class FactorRiskContributionOut(BaseModel):
    factor_id: str
    factor_code: str
    factor_name: str
    exposure: float
    marginal_risk: float
    component_risk: float
    percentage_of_total_risk: float


class SpecificRiskContributionOut(BaseModel):
    variance: float
    component_risk: float
    percentage_of_total_risk: float


class HoldingRiskContribution(BaseModel):
    symbol: str
    portfolio_weight: float
    marginal_risk: float
    component_risk: float
    percentage_of_total_risk: float
    specific_volatility: float
    specific_risk_confidence: float
    observation_count: int
    in_estimation_universe: bool
    fundamentals_source: str
    # "model" (a universe name), "fundamentals" (standardized with the
    # universe's statistics) or "returns" (ETFs and holdings with no estimated
    # sector: market beta and style exposures from their own returns)
    exposure_method: str


class UnmodeledHolding(BaseModel):
    symbol: str
    weight: float | None
    reason: str  # "no prices" | "fewer than 60 observations" | "no market value"
    detail: str | None = None


class LowConfidenceHolding(BaseModel):
    symbol: str
    # "synthetic fundamentals" | "sector factor not estimated"
    # | "specific-risk confidence below 0.5"
    reason: str
    detail: str | None = None


class RealizedVolatilityOut(BaseModel):
    """The modeled holdings' realized volatility (§29), at their current
    weights, on the risk version's own window and price source."""

    # EWMA with the covariance half-life (90 days), annualized
    ewma_volatility: float | None
    # plain sample volatility over every day used, annualized
    full_window_volatility: float | None
    half_life_days: float
    days_used: int  # days on which every modeled holding has a return
    first_date: str | None = None
    last_date: str | None = None
    modeled_volatility: float  # the report's total_volatility
    # modeled_volatility / ewma_volatility (and / full_window_volatility)
    ratio: float | None
    full_window_ratio: float | None
    symbols: list[str] = Field(default_factory=list)  # the modeled holdings
    disclosure: str
    detail: str | None = None  # why there is no number, when there is none


class BacktestBookOut(BaseModel):
    """One universe book of a risk version's stored backtest."""

    book: str
    description: str
    names: int
    predicted_volatility: float | None = None
    realized_volatility_ewma: float | None = None
    realized_volatility_full: float | None = None
    days_used: int | None = None
    first_date: str | None = None
    last_date: str | None = None
    ratio: float | None = None  # predicted / realized EWMA
    full_window_ratio: float | None = None
    passed: bool = Field(alias="pass")
    detail: str | None = None

    model_config = {"populate_by_name": True, "serialize_by_alias": True}


class RiskModelBacktestOut(BaseModel):
    """A risk version's stored §29 realized-vs-predicted report.
    Informational: it never decides whether the version activates."""

    passed: bool = Field(alias="pass")
    informational: bool = True
    band: list[float]
    half_life_days: float | None = None
    note: str | None = None
    books: list[BacktestBookOut] = Field(default_factory=list)
    error: str | None = None

    model_config = {"populate_by_name": True, "serialize_by_alias": True}


class PortfolioFactorRiskReport(BaseModel):
    """API response for a portfolio's factor risk decomposition (§14)."""

    portfolio_id: str
    workspace_id: str
    effective_date: str
    model_version: RiskModelVersionSummary
    price_source: str
    illustrative: bool
    units: str = "annualized"
    nav: float
    cash_weight: float
    total_variance: float
    total_volatility: float
    factor_variance: float
    specific_variance: float
    factor_variance_share: float
    specific_variance_share: float
    coverage: float
    reconciliation_residual: float
    reconciliation_tolerance: float
    reconciled: bool
    factor_contributions: list[FactorRiskContributionOut] = Field(default_factory=list)
    specific_contribution: SpecificRiskContributionOut
    holding_contributions: list[HoldingRiskContribution] = Field(default_factory=list)
    unmodeled: list[UnmodeledHolding] = Field(default_factory=list)
    low_confidence: list[LowConfidenceHolding] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)
    # §29: realized volatility of the modeled holdings, and the version's
    # stored backtest (None for a version stored without one).
    realized_volatility: RealizedVolatilityOut | None = None
    backtest: RiskModelBacktestOut | None = None


# --------------------------------------------------------------------------
# Batch 3: active risk against a benchmark (§15), served by
# GET /v1/portfolios/current/active-risk. Annualized like factor risk.


class BenchmarkWeightOut(BaseModel):
    symbol: str
    weight: float
    market_cap: float


class BenchmarkOut(BaseModel):
    """The benchmark active risk is measured against: a proxy built from the
    risk model's estimation universe, never an ETF or a real index."""

    id: str
    label: str
    description: str
    constituent_count: int
    weighting: str = "market_cap"
    weights: list[BenchmarkWeightOut] = Field(default_factory=list)
    disclosure: str


class ActiveFactorExposureOut(BaseModel):
    factor_id: str
    factor_code: str
    factor_name: str
    book_exposure: float
    benchmark_exposure: float
    active_exposure: float  # book - benchmark
    marginal_risk: float
    component_risk: float
    percentage_of_tracking_error: float


class ActiveSpecificContributionOut(BaseModel):
    variance: float
    component_risk: float
    percentage_of_tracking_error: float


class ActiveHoldingContribution(BaseModel):
    symbol: str
    portfolio_weight: float  # the book's (0 for a benchmark name not held)
    benchmark_weight: float  # 0 for a name outside the benchmark
    active_weight: float  # portfolio - benchmark
    marginal_risk: float
    component_risk: float
    percentage_of_tracking_error: float
    held: bool
    in_benchmark: bool
    in_estimation_universe: bool
    exposure_method: str


class PortfolioActiveRiskReport(BaseModel):
    """API response for a portfolio's active risk against a benchmark (§15)."""

    portfolio_id: str
    workspace_id: str
    effective_date: str
    model_version: RiskModelVersionSummary
    price_source: str
    illustrative: bool
    units: str = "annualized"
    benchmark: BenchmarkOut
    nav: float
    cash_weight: float
    tracking_error: float  # predicted, annualized volatility of book - benchmark
    tracking_variance: float
    factor_variance: float
    specific_variance: float
    factor_variance_share: float
    specific_variance_share: float
    coverage: float  # the book's, by gross weight (as factor-risk)
    active_coverage: float  # by gross active weight
    benchmark_coverage: float  # benchmark weight the model covers
    reconciliation_residual: float
    reconciliation_tolerance: float
    reconciled: bool
    factor_contributions: list[ActiveFactorExposureOut] = Field(default_factory=list)
    specific_contribution: ActiveSpecificContributionOut
    holding_contributions: list[ActiveHoldingContribution] = Field(default_factory=list)
    # The holdings with the largest |component| of tracking error, largest first.
    top_contributors: list[ActiveHoldingContribution] = Field(default_factory=list)
    unmodeled: list[UnmodeledHolding] = Field(default_factory=list)
    # Benchmark names the risk version has no estimate for (weight: benchmark's).
    benchmark_unmodeled: list[UnmodeledHolding] = Field(default_factory=list)
    low_confidence: list[LowConfidenceHolding] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Batch 3: realized factor attribution (§16), served by
# GET /v1/portfolios/current/factor-attribution. Returns are fractions of NAV
# (0.01 = 1%), daily or compounded over the period; never annualized.


class AttributionPeriodOut(BaseModel):
    """The period attributed and the risk version's factor-return window."""

    kind: str  # "mtd" | "qtd" | "ytd" | "custom"
    start_date: str  # as requested (mtd/qtd/ytd: the period's first calendar day)
    end_date: str
    first_day: str  # the first and last trading days attributed
    last_day: str
    trading_days: int
    anchor_date: str  # the version's data cutoff, which mtd/qtd/ytd count back from
    window_first_date: str
    window_last_date: str


class AttributionFactorOut(BaseModel):
    factor_id: str
    factor_code: str
    factor_name: str
    # The leg's exposure averaged over the period's days (constant when one set
    # of weights covers the period); for the active leg, book minus benchmark.
    exposure: float
    contribution: float  # linked over the period


class AttributionTotalsOut(BaseModel):
    """One leg's period totals, Carino-linked, so
    factor_total + specific + residual = realized."""

    realized: float  # compounded return over the period (active: book - benchmark)
    factor_total: float
    specific: float
    explained: float  # factor_total + specific
    residual: float  # realized - explained (unmodeled holdings, missing data)
    factors: list[AttributionFactorOut] = Field(default_factory=list)
    reconciliation_residual: float  # (factor_total + specific + residual) - realized


class AttributionDayLegOut(BaseModel):
    realized: float
    factor_total: float
    specific: float
    explained: float
    residual: float
    factors: dict[str, float] = Field(default_factory=dict)  # factor code -> contribution


class AttributionDayOut(BaseModel):
    date: str
    snapshot_id: str  # whose weights the book held that day
    book: AttributionDayLegOut
    benchmark: AttributionDayLegOut
    active: AttributionDayLegOut


class AttributionSnapshotOut(BaseModel):
    """A dated snapshot of the book whose weights were held over some days."""

    snapshot_id: str
    as_of: str
    first_day: str  # the first and last period days its weights were held
    last_day: str
    days: int
    # Of ``days``, those before this snapshot's own date: it is the earliest
    # snapshot, and its weights stand in for the book before it existed.
    days_before_as_of: int
    current: bool  # the workspace's current book
    nav: float
    cash_weight: float
    coverage: float
    unmodeled: list[UnmodeledHolding] = Field(default_factory=list)


class PortfolioFactorAttributionReport(BaseModel):
    """API response for a book's realized factor attribution (§16)."""

    portfolio_id: str
    workspace_id: str
    effective_date: str
    label: str
    model_version: RiskModelVersionSummary
    price_source: str
    illustrative: bool
    units: str = "return"
    linking: str = "carino"
    period: AttributionPeriodOut
    book: AttributionTotalsOut
    benchmark: BenchmarkOut
    benchmark_attribution: AttributionTotalsOut
    active: AttributionTotalsOut  # book - benchmark, bucket by bucket
    daily: list[AttributionDayOut] = Field(default_factory=list)
    snapshots: list[AttributionSnapshotOut] = Field(default_factory=list)
    # Days whose weights came from a later snapshot (before the earliest one).
    days_using_later_snapshot: int
    # The book's coverage by gross weight, averaged over the period's days.
    coverage: float
    unmodeled: list[UnmodeledHolding] = Field(default_factory=list)
    low_confidence: list[LowConfidenceHolding] = Field(default_factory=list)
    benchmark_coverage: float
    benchmark_unmodeled: list[UnmodeledHolding] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)
