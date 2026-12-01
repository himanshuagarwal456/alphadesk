"""Factor model, portfolio factor-exposure (Batch 1), factor-risk (Batch 2),
active-risk and factor-attribution (Batch 3) APIs."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from tradingagents.api.deps import get_db_session, get_workspace_id
from tradingagents.factor_intelligence.active_risk import (
    DEFAULT_BENCHMARK_ID,
    UnknownBenchmarkError,
)
from tradingagents.factor_intelligence.attribution import AttributionError
from tradingagents.factor_intelligence.portfolio_risk import BookNotWeightableError
from tradingagents.factor_intelligence.schemas import (
    FactorDefinition,
    FactorModelVersion,
    PortfolioActiveRiskReport,
    PortfolioFactorAttributionReport,
    PortfolioFactorExposureReport,
    PortfolioFactorRiskReport,
)
from tradingagents.factor_intelligence.service import (
    FactorIntelligenceService,
    RiskModelBuildInProgressError,
    RiskModelValidationError,
)

router = APIRouter(prefix="/factor-models")


@router.get("", response_model=list[FactorModelVersion])
def list_factor_models(
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
) -> list[FactorModelVersion]:
    return FactorIntelligenceService(session, workspace_id=workspace_id).list_models()


@router.get("/factors", response_model=list[FactorDefinition])
def list_factors(
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
) -> list[FactorDefinition]:
    return FactorIntelligenceService(session, workspace_id=workspace_id).list_factors()


@router.get("/{version_id}", response_model=FactorModelVersion)
def get_factor_model(
    version_id: str,
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
) -> FactorModelVersion:
    model = FactorIntelligenceService(session, workspace_id=workspace_id).get_model(
        version_id
    )
    if model is None:
        raise HTTPException(status_code=404, detail="factor model not found")
    return model


portfolio_factors_router = APIRouter(prefix="/portfolios")


@portfolio_factors_router.get(
    "/current/factor-exposures",
    response_model=PortfolioFactorExposureReport,
)
def current_factor_exposures(
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
    as_of: str | None = None,
    model_version: str | None = Query(default=None, alias="model_version"),
) -> PortfolioFactorExposureReport:
    try:
        return FactorIntelligenceService(
            session, workspace_id=workspace_id
        ).analyze_current_portfolio(as_of=as_of, model_version_id=model_version)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


_PRICE_SOURCE_DESCRIPTION = (
    "Prices for the risk model: auto (live, falling back to illustrative "
    "fixture prices), live or fixture. Default: ALPHADESK_FACTOR_PRICE_SOURCE, "
    "else auto. Under auto a fixture version already built for the date is "
    "reused; pass live to estimate that date on live prices."
)


@portfolio_factors_router.get(
    "/current/factor-risk",
    response_model=PortfolioFactorRiskReport,
)
def current_factor_risk(
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
    price_source: Literal["auto", "live", "fixture"] | None = Query(
        default=None, description=_PRICE_SOURCE_DESCRIPTION
    ),
) -> PortfolioFactorRiskReport:
    """Factor risk of the current book (§14) with the risk version for the
    book's date, estimated on demand the first time and reused after."""
    service = FactorIntelligenceService(session, workspace_id=workspace_id)
    return _risk_errors_to_http(
        session, lambda: service.analyze_current_portfolio_risk(price_source=price_source)
    )


_BENCHMARK_ID_DESCRIPTION = (
    "The benchmark: us-large-cap-proxy-50, the risk model's 50-stock "
    "estimation universe weighted by its stored market caps (a proxy, "
    "not SPY). The only one."
)


@portfolio_factors_router.get(
    "/current/active-risk",
    response_model=PortfolioActiveRiskReport,
)
def current_active_risk(
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
    price_source: Literal["auto", "live", "fixture"] | None = Query(
        default=None, description=_PRICE_SOURCE_DESCRIPTION
    ),
    benchmark_id: str = Query(
        default=DEFAULT_BENCHMARK_ID, description=_BENCHMARK_ID_DESCRIPTION
    ),
) -> PortfolioActiveRiskReport:
    """Active risk and tracking error of the current book against a benchmark
    (§15), with the same risk version factor-risk uses for the book's date."""
    service = FactorIntelligenceService(session, workspace_id=workspace_id)
    try:
        return _risk_errors_to_http(
            session,
            lambda: service.analyze_current_portfolio_active_risk(
                price_source=price_source, benchmark_id=benchmark_id
            ),
        )
    except UnknownBenchmarkError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@portfolio_factors_router.get(
    "/current/factor-attribution",
    response_model=PortfolioFactorAttributionReport,
)
def current_factor_attribution(
    workspace_id: str = Depends(get_workspace_id),
    session: Session = Depends(get_db_session),
    period: Literal["mtd", "qtd", "ytd", "custom"] | None = Query(
        default=None,
        description=(
            "mtd, qtd or ytd, counted back from the risk model's data cutoff "
            "(default mtd), or custom, which start_date implies."
        ),
    ),
    start_date: date | None = Query(
        default=None, description="First day of a custom period (YYYY-MM-DD)."
    ),
    end_date: date | None = Query(
        default=None,
        description="Last day of a custom period (YYYY-MM-DD); default the data cutoff.",
    ),
    benchmark_id: str = Query(
        default=DEFAULT_BENCHMARK_ID, description=_BENCHMARK_ID_DESCRIPTION
    ),
    price_source: Literal["auto", "live", "fixture"] | None = Query(
        default=None, description=_PRICE_SOURCE_DESCRIPTION
    ),
) -> PortfolioFactorAttributionReport:
    """Realized factor attribution (§16) of the current book over a period
    inside the risk version's factor-return window: what explained past
    returns, not predicted risk. Uses the risk version factor-risk uses for
    the book's date; weights from the workspace's dated snapshots."""
    service = FactorIntelligenceService(session, workspace_id=workspace_id)
    try:
        return _risk_errors_to_http(
            session,
            lambda: service.analyze_current_portfolio_attribution(
                price_source=price_source,
                benchmark_id=benchmark_id,
                period=period,
                start_date=start_date.isoformat() if start_date else None,
                end_date=end_date.isoformat() if end_date else None,
            ),
        )
    except (UnknownBenchmarkError, AttributionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _risk_errors_to_http(session: Session, call):
    """Run a risk-model analysis, mapping its errors to HTTP errors."""
    try:
        return call()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except RiskModelValidationError as exc:
        # Keep the FAILED version and its report, so the date is not re-estimated.
        session.commit()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RiskModelBuildInProgressError as exc:
        raise HTTPException(
            status_code=503, detail=str(exc), headers={"Retry-After": "5"}
        ) from exc
    except BookNotWeightableError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
