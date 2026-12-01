"""Portfolio Factor Intelligence application service (Batch 1 exposures,
Batch 2 risk models, Batch 3 active risk and realized attribution)."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

import pandas as pd
from sqlalchemy.orm import Session

from tradingagents.factor_intelligence import (
    active_risk,
    attribution,
    portfolio_risk,
    prices,
    risk_model as risk_models,
)
from tradingagents.factor_intelligence.catalog import (
    MODEL_NAME,
    active_model_version,
    default_factor_definitions,
)
from tradingagents.factor_intelligence.exposures import (
    aggregate_portfolio_exposures,
    build_security_exposures,
)
from tradingagents.factor_intelligence.fixtures import (
    fixture_snapshot,
    fixture_universe,
    synthetic_snapshot_from_position,
)
from tradingagents.factor_intelligence.schemas import (
    FactorDefinition,
    FactorModelVersion,
    ModelStatus,
    PortfolioActiveRiskReport,
    PortfolioFactorAttributionReport,
    PortfolioFactorExposureReport,
    PortfolioFactorRiskReport,
    SecurityFactorExposure,
    SecurityFundamentalSnapshot,
)
from tradingagents.persistence.repositories.factor_intelligence import (
    FactorIntelligenceRepository,
)
from tradingagents.persistence.repositories.portfolios import PortfolioRepository
from tradingagents.persistence.repositories.state import PortfolioStateRepository
from tradingagents.portfolio.schemas import Portfolio
from tradingagents.portfolio.service import CURRENT_SNAPSHOT_ID

logger = logging.getLogger(__name__)


class RiskModelValidationError(RuntimeError):
    """The risk version for the requested date failed validation (§23), now or
    when it was built. It is stored FAILED with its report and is never
    active; ``active`` is the risk version that stays active (None if none).

    The FAILED version and its report are only flushed: commit the session
    (do not roll it back) to keep them, so the date is not re-estimated.
    """

    def __init__(
        self,
        version: FactorModelVersion,
        report: dict[str, Any] | None,
        active: FactorModelVersion | None,
    ):
        failed = ", ".join((report or {}).get("failed", [])) or "unknown"
        super().__init__(
            f"risk model {version.id} for {version.effective_date} failed validation: {failed}"
        )
        self.version = version
        self.report = report
        self.active = active


class RiskModelBuildInProgressError(RuntimeError):
    """The risk version for the requested date is stored but still building."""

    def __init__(self, version: FactorModelVersion):
        super().__init__(f"risk model {version.id} is {version.status.value}")
        self.version = version


def _same_methodology(stored: FactorModelVersion, current: FactorModelVersion) -> bool:
    """True when ``stored`` was made under ``current``'s version, methodology
    and estimation parameters (compared as stored, i.e. as JSON)."""
    return (
        stored.version == current.version
        and stored.methodology_version == current.methodology_version
        and stored.estimation_parameters
        == current.model_dump(mode="json")["estimation_parameters"]
    )


class FactorIntelligenceService:
    def __init__(self, session: Session, *, workspace_id: str):
        self._session = session
        self._workspace_id = workspace_id
        self._repo = FactorIntelligenceRepository(session)

    def ensure_catalog(self, *, as_of: str | None = None) -> FactorModelVersion:
        """The active Batch 1 exposure model (by name: a risk version never
        stands in for it), created on first use.

        The stored active model is kept while its version, methodology and
        estimation parameters are the current ones. Otherwise (e.g. a 1.0.0
        model stored before 1.1.0 neutralized LIQUIDITY against SIZE) the
        current version is stored and made active, and the old one is
        archived. Nothing is deleted: exposures stored under the old model
        keep its id.
        """
        current = active_model_version(as_of=as_of or date.today().isoformat())
        existing = self._repo.get_active_model(MODEL_NAME)
        if existing is not None and _same_methodology(existing, current):
            return existing
        for factor in current.factor_definitions:
            self._repo.upsert_factor(factor)
        stored = self._repo.save_model(current)
        if stored.status != ModelStatus.ACTIVE:
            # Only after a downgrade: the current id was archived by a newer
            # version. Label exposures with it anyway; statuses only move forward.
            logger.warning(
                "Batch 1 model %s is stored %s; using it without reactivating",
                stored.id,
                stored.status.value,
            )
            return stored
        for model in self._repo.list_models(MODEL_NAME):
            if model.status == ModelStatus.ACTIVE and model.id != stored.id:
                try:
                    self._repo.set_model_status(
                        model.id or "", ModelStatus.ACTIVE, ModelStatus.ARCHIVED
                    )
                except ValueError:
                    # Another request archived it first (compare-and-set): done.
                    continue
                logger.info("Batch 1 model %s archived; %s is active", model.id, stored.id)
        return stored

    def list_factors(self) -> list[FactorDefinition]:
        self.ensure_catalog()
        factors = self._repo.list_factors()
        return factors or default_factor_definitions()

    def list_models(self) -> list[FactorModelVersion]:
        self.ensure_catalog()
        return self._repo.list_models()

    def get_model(self, version_id: str) -> FactorModelVersion | None:
        self.ensure_catalog()
        return self._repo.get_model(version_id)

    def build_security_exposures(
        self,
        snapshots: list[SecurityFundamentalSnapshot],
        *,
        model: FactorModelVersion | None = None,
        persist: bool = True,
    ) -> list[SecurityFactorExposure]:
        model = model or self.ensure_catalog(
            as_of=snapshots[0].as_of if snapshots else None
        )
        exposures = build_security_exposures(snapshots, model=model)
        if persist:
            self._repo.save_security_exposures(exposures)
        return exposures

    def analyze_portfolio(
        self,
        portfolio: Portfolio,
        *,
        as_of: str | None = None,
        snapshots: list[SecurityFundamentalSnapshot] | None = None,
        model_version_id: str | None = None,
        portfolio_id: str | None = None,
        persist: bool = True,
    ) -> PortfolioFactorExposureReport:
        day = as_of or portfolio.as_of or date.today().isoformat()
        model = self.get_model(model_version_id) if model_version_id else None
        if model is None or model.name != MODEL_NAME:
            # Only a Batch 1 exposure model labels exposures; a risk version
            # id (or an unknown one) falls back to the active Batch 1 model.
            model = self.ensure_catalog(as_of=day)

        symbols = [p.symbol for p in portfolio.open_positions]
        if snapshots is None:
            snapshots = []
            for symbol in symbols:
                snap = fixture_snapshot(symbol, as_of=day)
                if snap is None:
                    pos = next(p for p in portfolio.open_positions if p.symbol == symbol)
                    snap = synthetic_snapshot_from_position(
                        symbol, as_of=day, market_value=pos.market_value
                    )
                snapshots.append(snap)
            # Enrich cross-section with fixture peers so z-scores are meaningful.
            peer_symbols = ["AAPL", "MSFT", "AMD", "NVDA", "JPM", "XOM", "NEE", "SPY", "GLD"]
            have = {s.symbol for s in snapshots}
            for peer in fixture_universe(peer_symbols, as_of=day):
                if peer.symbol not in have:
                    snapshots.append(peer)

        security_exposures = self.build_security_exposures(
            snapshots, model=model, persist=persist
        )
        # Keep only portfolio symbols in the report detail (peers used for z-score only).
        portfolio_secs = [e for e in security_exposures if e.symbol in set(symbols)]
        pid = portfolio_id or CURRENT_SNAPSHOT_ID
        exposures, coverage, unmodeled = aggregate_portfolio_exposures(
            portfolio=portfolio,
            security_exposures=portfolio_secs,
            model=model,
            workspace_id=self._workspace_id,
            portfolio_id=pid,
            effective_date=day,
        )
        if persist:
            self._repo.save_portfolio_exposures(exposures)
        return PortfolioFactorExposureReport(
            portfolio_id=pid,
            workspace_id=self._workspace_id,
            model_version=model,
            effective_date=day,
            coverage=round(coverage, 6),
            unmodeled_symbols=unmodeled,
            exposures=exposures,
            security_exposures=portfolio_secs,
        )

    def _current_book(self) -> tuple[str, Portfolio]:
        """The workspace's current book and its snapshot id (KeyError if none)."""
        controls = PortfolioStateRepository(self._session).get_controls(self._workspace_id)
        snapshot_id = controls.current_snapshot_id or CURRENT_SNAPSHOT_ID
        book = PortfolioRepository(self._session).get(self._workspace_id, snapshot_id)
        if book is None and snapshot_id != CURRENT_SNAPSHOT_ID:
            book = PortfolioRepository(self._session).get(
                self._workspace_id, CURRENT_SNAPSHOT_ID
            )
            snapshot_id = CURRENT_SNAPSHOT_ID
        if book is None:
            raise KeyError("no current portfolio")
        return snapshot_id, book

    def analyze_current_portfolio(
        self,
        *,
        as_of: str | None = None,
        model_version_id: str | None = None,
    ) -> PortfolioFactorExposureReport:
        snapshot_id, book = self._current_book()
        return self.analyze_portfolio(
            book,
            as_of=as_of or book.as_of,
            model_version_id=model_version_id,
            portfolio_id=snapshot_id,
        )

    # ------------------------------------------------------------------
    # Batch 2: versioned risk models, estimated on demand

    def get_active_risk_model(self) -> FactorModelVersion | None:
        return self._repo.get_active_model(risk_models.RISK_MODEL_NAME)

    def ensure_risk_model(
        self, as_of: str | None = None, *, source: str | None = None
    ) -> FactorModelVersion:
        """The risk version for ``as_of`` and the price source, estimated on demand.

        ``source`` (else ``ALPHADESK_FACTOR_PRICE_SOURCE``, else auto) picks the
        prices. A version already stored for the date, source and current
        parameters is returned without loading prices or estimating (under auto,
        a live version is preferred to a fixture one). Otherwise prices are
        loaded, a BUILDING version is inserted, estimated, moved to VALIDATING,
        checked (§23) and moved to ACTIVE, archiving the previous active risk
        version; or to FAILED with its report, leaving the previous one active,
        and ``RiskModelValidationError`` is raised.

        A version stored ACTIVE or ARCHIVED (validated, later superseded) is
        returned as is; a FAILED one raises ``RiskModelValidationError`` again
        without re-estimating.
        """
        day = as_of or date.today().isoformat()
        requested = prices.resolve_price_source(source)
        candidates = ("live", "fixture") if requested == "auto" else (requested,)
        for price_source in candidates:
            found = self._repo.get_model(risk_models.risk_model_version_id(day, price_source))
            if found is not None:
                return self._settled(found)

        history = prices.load_price_history(as_of=day, source=requested)
        last = history.returns.index[-1] if len(history.returns.index) else None
        version = risk_models.new_risk_model_version(
            day,
            history.price_source,
            data_cutoff=pd.Timestamp(last).strftime("%Y-%m-%d") if last is not None else None,
        )
        stored, inserted = self._repo.insert_model(version)
        if not inserted:
            return self._settled(stored)
        return self._build(version, history)

    def _settled(self, version: FactorModelVersion) -> FactorModelVersion:
        if version.status in (ModelStatus.ACTIVE, ModelStatus.ARCHIVED):
            return version
        if version.status == ModelStatus.FAILED:
            raise RiskModelValidationError(
                version,
                self._repo.get_validation_report(version.id),
                self.get_active_risk_model(),
            )
        raise RiskModelBuildInProgressError(version)

    def _build(
        self, version: FactorModelVersion, history: prices.PriceHistory
    ) -> FactorModelVersion:
        vid = version.id
        logger.info(
            "estimating risk model %s for %s on %s prices",
            vid,
            version.effective_date,
            history.price_source,
        )
        try:
            estimate = risk_models.estimate_risk_model(history, as_of=version.effective_date)
        except ValueError as exc:
            report = risk_models.estimation_error_report(exc)
            self._repo.save_validation_report(vid, report.to_json_dict())
            failed = self._repo.set_model_status(vid, ModelStatus.BUILDING, ModelStatus.FAILED)
            logger.warning("risk model %s failed to estimate: %s", vid, exc)
            raise RiskModelValidationError(
                failed, report.to_json_dict(), self.get_active_risk_model()
            ) from exc
        self._repo.save_risk_estimates(
            vid,
            factor_returns=estimate.factor_return_rows(),
            covariance=estimate.covariance_record(),
            specific_risk=estimate.specific_risk_rows(),
            residuals=estimate.residual_rows(),
        )
        self._repo.set_model_status(vid, ModelStatus.BUILDING, ModelStatus.VALIDATING)

        report = risk_models.validate_estimate(estimate).to_json_dict()
        # §29 realized vs predicted, stored with the §23 report. Informational:
        # ``pass`` stays the §23 verdict, so a backtest miss never fails a version.
        report["backtest"] = risk_models.backtest_estimate(estimate)
        self._repo.save_validation_report(vid, report)
        if not report["pass"]:
            failed = self._repo.set_model_status(vid, ModelStatus.VALIDATING, ModelStatus.FAILED)
            logger.warning(
                "risk model %s failed validation (%s); the active version is unchanged",
                vid,
                ", ".join(report["failed"]),
            )
            raise RiskModelValidationError(failed, report, self.get_active_risk_model())
        active = self._repo.activate_model(vid)
        logger.info("risk model %s is active", vid)
        return active

    def load_risk_model(self, version_id: str) -> risk_models.StoredRiskModel:
        """A stored risk version with its factor returns, covariance, specific
        risk and validation report (residuals: ``risk_model_residuals``)."""
        version = self._repo.get_model(version_id)
        if version is None or not risk_models.is_risk_model(version):
            raise KeyError(f"no risk model version {version_id}")
        return risk_models.StoredRiskModel.from_records(
            version,
            factor_returns=self._repo.get_factor_returns(version_id),
            covariance=self._repo.get_factor_covariance(version_id),
            specific_risk=self._repo.get_specific_risk(version_id),
            validation_report=self._repo.get_validation_report(version_id),
        )

    def analyze_current_portfolio_risk(
        self, *, price_source: str | None = None
    ) -> PortfolioFactorRiskReport:
        """Factor risk (§14) of the current book with the risk version for the
        book's date, built on demand (``ensure_risk_model``) or reused.

        The version is looked up by the book's date, never as "whichever risk
        version is active", so building another date's version does not change
        this book's numbers. Nothing per portfolio is persisted. Raises
        ``KeyError`` with no current book,
        ``portfolio_risk.BookNotWeightableError`` when the book's NAV is not
        positive, and the ``ensure_risk_model`` errors.
        """
        snapshot_id, book = self._current_book()
        day = book.as_of or date.today().isoformat()
        version = self.ensure_risk_model(day, source=price_source)
        return portfolio_risk.portfolio_factor_risk(
            book,
            self.load_risk_model(version.id or ""),
            workspace_id=self._workspace_id,
            portfolio_id=snapshot_id,
            requested_source=prices.resolve_price_source(price_source),
        )

    def analyze_current_portfolio_active_risk(
        self,
        *,
        price_source: str | None = None,
        benchmark_id: str = active_risk.DEFAULT_BENCHMARK_ID,
    ) -> PortfolioActiveRiskReport:
        """Active risk (§15) of the current book against ``benchmark_id``,
        with the risk version for the book's date, found as
        ``analyze_current_portfolio_risk`` finds it.

        Raises ``active_risk.UnknownBenchmarkError`` for an unknown benchmark
        (before any version is built), and otherwise what
        ``analyze_current_portfolio_risk`` raises.
        """
        active_risk.check_benchmark_id(benchmark_id)
        snapshot_id, book = self._current_book()
        day = book.as_of or date.today().isoformat()
        version = self.ensure_risk_model(day, source=price_source)
        return active_risk.portfolio_active_risk(
            book,
            self.load_risk_model(version.id or ""),
            workspace_id=self._workspace_id,
            portfolio_id=snapshot_id,
            benchmark_id=benchmark_id,
            requested_source=prices.resolve_price_source(price_source),
        )

    def _dated_snapshots(
        self, snapshot_id: str, book: Portfolio, day: str
    ) -> list[attribution.DatedSnapshot]:
        """The book's dated snapshots up to ``day`` (the current book's date),
        one per date, oldest first. The current book stands for its date; on
        another date the snapshot saved last does. A snapshot whose date is not
        YYYY-MM-DD is skipped."""
        by_date: dict[str, attribution.DatedSnapshot] = {}
        for sid, as_of, portfolio in PortfolioRepository(self._session).list_dated(
            self._workspace_id
        ):
            try:
                as_of = date.fromisoformat(as_of).isoformat()
            except ValueError:
                continue
            if as_of <= day:
                by_date[as_of] = attribution.DatedSnapshot(sid, as_of, portfolio)
        by_date[day] = attribution.DatedSnapshot(snapshot_id, day, book, current=True)
        return [by_date[d] for d in sorted(by_date)]

    def analyze_current_portfolio_attribution(
        self,
        *,
        price_source: str | None = None,
        benchmark_id: str = active_risk.DEFAULT_BENCHMARK_ID,
        period: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> PortfolioFactorAttributionReport:
        """Realized factor attribution (§16) of the current book over a period
        of the risk version for the book's date (found as
        ``analyze_current_portfolio_risk`` finds it), with weights from the
        workspace's dated snapshots, against ``benchmark_id``.

        Raises ``active_risk.UnknownBenchmarkError`` for an unknown benchmark
        (before any version is built), ``attribution.AttributionError`` for a
        period the version's window cannot serve, and otherwise what
        ``analyze_current_portfolio_risk`` raises.
        """
        active_risk.check_benchmark_id(benchmark_id)
        snapshot_id, book = self._current_book()
        day = book.as_of or date.today().isoformat()
        version = self.ensure_risk_model(day, source=price_source)
        model = self.load_risk_model(version.id or "")
        resolved = attribution.resolve_period(
            [str(d) for d in model.factor_returns.index],
            anchor=version.data_cutoff,
            period=period,
            start_date=start_date,
            end_date=end_date,
        )
        return attribution.portfolio_factor_attribution(
            self._dated_snapshots(snapshot_id, book, day),
            model,
            resolved,
            workspace_id=self._workspace_id,
            portfolio_id=snapshot_id,
            benchmark_id=benchmark_id,
            requested_source=prices.resolve_price_source(price_source),
        )

    def risk_model_residuals(self, version_id: str):
        """dates x symbols residuals of a stored risk version (NaN where none)."""
        return risk_models.residuals_frame(self._repo.get_residuals(version_id))
