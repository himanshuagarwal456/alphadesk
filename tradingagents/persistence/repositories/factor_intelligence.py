"""Factor intelligence persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tradingagents.factor_intelligence.schemas import (
    FactorDefinition,
    FactorModelVersion,
    ModelStatus,
    PortfolioFactorExposure,
    SecurityFactorExposure,
)

from ..models import (
    FactorCovarianceRow,
    FactorDefinitionRow,
    FactorModelValidationReportRow,
    FactorModelVersionRow,
    FactorReturnRow,
    PortfolioFactorExposureRow,
    SecurityFactorExposureRow,
    SecurityResidualRow,
    SecuritySpecificRiskRow,
)

# The status moves a version may make. BUILDING -> VALIDATING -> ACTIVE or
# FAILED; an active version is archived when another of its name activates.
# FAILED and ARCHIVED are final.
ALLOWED_TRANSITIONS: dict[ModelStatus, tuple[ModelStatus, ...]] = {
    ModelStatus.BUILDING: (ModelStatus.VALIDATING, ModelStatus.FAILED),
    ModelStatus.VALIDATING: (ModelStatus.ACTIVE, ModelStatus.FAILED),
    ModelStatus.ACTIVE: (ModelStatus.ARCHIVED,),
}


class FactorIntelligenceRepository:
    def __init__(self, session: Session):
        self._session = session

    def upsert_factor(self, factor: FactorDefinition) -> FactorDefinition:
        data = factor.model_dump(mode="json")
        row = self._session.scalars(
            select(FactorDefinitionRow).where(FactorDefinitionRow.id == factor.id)
        ).first()
        now = datetime.now(timezone.utc)
        if row is None:
            self._session.add(
                FactorDefinitionRow(
                    id=factor.id,
                    code=factor.code,
                    name=factor.name,
                    category=factor.category.value,
                    status=factor.status,
                    payload=data,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            row.code = factor.code
            row.name = factor.name
            row.category = factor.category.value
            row.status = factor.status
            row.payload = data
            row.updated_at = now
        self._session.flush()
        return factor

    def list_factors(self) -> list[FactorDefinition]:
        rows = self._session.scalars(
            select(FactorDefinitionRow).order_by(FactorDefinitionRow.code.asc())
        )
        return [FactorDefinition.model_validate(row.payload) for row in rows]

    # ------------------------------------------------------------------
    # Model versions: insert-only. A stored version's content (payload) is
    # never rewritten; only its status moves, along ALLOWED_TRANSITIONS.

    def _model_row(self, version_id: str) -> FactorModelVersionRow | None:
        return self._session.scalars(
            select(FactorModelVersionRow).where(FactorModelVersionRow.id == version_id)
        ).first()

    @staticmethod
    def _to_model(row: FactorModelVersionRow) -> FactorModelVersion:
        model = FactorModelVersion.model_validate(row.payload)
        # The status column is the version's current status; the payload
        # keeps the status it was inserted with.
        model.status = ModelStatus(row.status)
        return model

    def insert_model(self, model: FactorModelVersion) -> tuple[FactorModelVersion, bool]:
        """Insert ``model`` unless its id exists. Returns the stored version and
        whether this call inserted it. An existing version is never updated:
        when a concurrent insert of the same id got there first, its row is
        reused, neither failing nor overwritten."""
        row = self._model_row(model.id)
        if row is not None:
            return self._to_model(row), False
        inserted = self._insert_model_row(model)
        row = self._model_row(model.id)
        if row is None:  # pragma: no cover - the insert or the winner's row is there
            raise RuntimeError(f"factor model version {model.id} was not stored")
        return self._to_model(row), inserted

    def _insert_model_row(self, model: FactorModelVersion) -> bool:
        """INSERT ... ON CONFLICT DO NOTHING; True when this call inserted."""
        values = {
            "id": model.id,
            "name": model.name,
            "version": model.version,
            "status": model.status.value,
            "effective_date": model.effective_date,
            "payload": model.model_dump(mode="json"),
            "created_at": model.created_at,
            "updated_at": datetime.now(timezone.utc),
        }
        dialect = self._session.get_bind().dialect.name
        if dialect == "sqlite":
            stmt = sqlite_insert(FactorModelVersionRow).values(**values).on_conflict_do_nothing()
        elif dialect == "postgresql":
            stmt = postgresql_insert(FactorModelVersionRow).values(**values).on_conflict_do_nothing()
        else:  # other dialects: a unique violation means someone else inserted it
            try:
                with self._session.begin_nested():
                    self._session.execute(insert(FactorModelVersionRow).values(**values))
            except IntegrityError:
                return False
            return True
        return self._session.execute(stmt).rowcount == 1

    def save_model(self, model: FactorModelVersion) -> FactorModelVersion:
        """Insert-only save: returns the stored version (the existing one, unchanged,
        when the id is already stored)."""
        return self.insert_model(model)[0]

    def set_model_status(
        self, version_id: str, from_status: ModelStatus, to_status: ModelStatus
    ) -> FactorModelVersion:
        """Move a version from ``from_status`` to ``to_status`` (compare-and-set)."""
        if to_status not in ALLOWED_TRANSITIONS.get(from_status, ()):
            raise ValueError(f"status cannot move {from_status.value} -> {to_status.value}")
        moved = self._session.execute(
            update(FactorModelVersionRow)
            .where(
                FactorModelVersionRow.id == version_id,
                FactorModelVersionRow.status == from_status.value,
            )
            .values(status=to_status.value, updated_at=datetime.now(timezone.utc))
            .execution_options(synchronize_session="fetch")
        ).rowcount
        row = self._model_row(version_id)
        if row is None:
            raise KeyError(f"no factor model version {version_id}")
        if moved != 1:
            raise ValueError(
                f"version {version_id} is {row.status}, not {from_status.value}; "
                f"cannot move it to {to_status.value}"
            )
        self._session.refresh(row)
        return self._to_model(row)

    def activate_model(self, version_id: str) -> FactorModelVersion:
        """VALIDATING -> ACTIVE, archiving the active version(s) of the same model
        name only. Refused unless the version has a stored passing report."""
        row = self._model_row(version_id)
        if row is None:
            raise KeyError(f"no factor model version {version_id}")
        report = self._report_row(version_id)
        if report is None or not report.passed:
            raise ValueError(f"version {version_id} has no passing validation report")
        # Move this version first, so a refused move archives nothing.
        active = self.set_model_status(version_id, ModelStatus.VALIDATING, ModelStatus.ACTIVE)
        self._session.execute(
            update(FactorModelVersionRow)
            .where(
                FactorModelVersionRow.name == row.name,
                FactorModelVersionRow.status == ModelStatus.ACTIVE.value,
                FactorModelVersionRow.id != version_id,
            )
            .values(status=ModelStatus.ARCHIVED.value, updated_at=datetime.now(timezone.utc))
            .execution_options(synchronize_session="fetch")
        )
        return active

    def get_model(self, version_id: str) -> FactorModelVersion | None:
        row = self._model_row(version_id)
        return None if row is None else self._to_model(row)

    def get_active_model(self, name: str) -> FactorModelVersion | None:
        """The newest active version of the model called ``name``."""
        row = self._session.scalars(
            select(FactorModelVersionRow)
            .where(
                FactorModelVersionRow.name == name,
                FactorModelVersionRow.status == ModelStatus.ACTIVE.value,
            )
            .order_by(FactorModelVersionRow.created_at.desc(), FactorModelVersionRow.pk.desc())
        ).first()
        return None if row is None else self._to_model(row)

    def list_models(self, name: str | None = None) -> list[FactorModelVersion]:
        query = select(FactorModelVersionRow)
        if name is not None:
            query = query.where(FactorModelVersionRow.name == name)
        rows = self._session.scalars(
            query.order_by(FactorModelVersionRow.created_at.desc(), FactorModelVersionRow.pk.desc())
        )
        return [self._to_model(row) for row in rows]

    # ------------------------------------------------------------------
    # Risk-model estimates (Batch 2), written once per version.

    def save_risk_estimates(
        self,
        version_id: str,
        *,
        factor_returns: list[dict[str, Any]],
        covariance: dict[str, Any],
        specific_risk: list[dict[str, Any]],
        residuals: list[dict[str, Any]],
    ) -> None:
        """Store a version's estimates. Refused when the version already has any:
        estimates are written once, by whoever inserted the version."""
        exists = self._session.scalars(
            select(FactorCovarianceRow.pk).where(FactorCovarianceRow.model_version_id == version_id)
        ).first()
        if exists is not None:
            raise ValueError(f"version {version_id} already has stored estimates")
        for day in factor_returns:
            self._session.add(
                FactorReturnRow(
                    model_version_id=version_id,
                    date=day["date"],
                    factor_returns=day["factor_returns"],
                    standard_errors=day["standard_errors"],
                    t_statistics=day["t_statistics"],
                    observation_count=day["observation_count"],
                    r_squared=day["r_squared"],
                    condition_number=day["condition_number"],
                    clipped_count=day["clipped_count"],
                    skipped=day["skipped"],
                    skip_reason=day["skip_reason"],
                )
            )
        self._session.add(
            FactorCovarianceRow(
                model_version_id=version_id,
                factor_codes=covariance["factor_codes"],
                matrix=covariance["matrix"],
                observation_count=covariance["observation_count"],
                payload=covariance,
            )
        )
        for sec in specific_risk:
            self._session.add(
                SecuritySpecificRiskRow(
                    model_version_id=version_id,
                    symbol=sec["symbol"],
                    status=sec["status"],
                    observation_count=sec["observation_count"],
                    specific_variance=sec["specific_variance"],
                    specific_volatility=sec["specific_volatility"],
                    payload=sec,
                )
            )
        for res in residuals:
            self._session.add(
                SecurityResidualRow(
                    model_version_id=version_id,
                    symbol=res["symbol"],
                    observation_count=res["observation_count"],
                    payload=res,
                )
            )
        self._session.flush()

    def get_factor_returns(self, version_id: str) -> list[dict[str, Any]]:
        rows = self._session.scalars(
            select(FactorReturnRow)
            .where(FactorReturnRow.model_version_id == version_id)
            .order_by(FactorReturnRow.date.asc())
        )
        return [
            {
                "date": r.date,
                "factor_returns": r.factor_returns,
                "standard_errors": r.standard_errors,
                "t_statistics": r.t_statistics,
                "observation_count": r.observation_count,
                "r_squared": r.r_squared,
                "condition_number": r.condition_number,
                "clipped_count": r.clipped_count,
                "skipped": r.skipped,
                "skip_reason": r.skip_reason,
            }
            for r in rows
        ]

    def get_factor_covariance(self, version_id: str) -> dict[str, Any] | None:
        row = self._session.scalars(
            select(FactorCovarianceRow).where(FactorCovarianceRow.model_version_id == version_id)
        ).first()
        return None if row is None else dict(row.payload)

    def get_specific_risk(self, version_id: str) -> list[dict[str, Any]]:
        rows = self._session.scalars(
            select(SecuritySpecificRiskRow)
            .where(SecuritySpecificRiskRow.model_version_id == version_id)
            .order_by(SecuritySpecificRiskRow.pk.asc())
        )
        return [dict(r.payload) for r in rows]

    def get_residuals(self, version_id: str) -> list[dict[str, Any]]:
        rows = self._session.scalars(
            select(SecurityResidualRow)
            .where(SecurityResidualRow.model_version_id == version_id)
            .order_by(SecurityResidualRow.pk.asc())
        )
        return [dict(r.payload) for r in rows]

    def _report_row(self, version_id: str) -> FactorModelValidationReportRow | None:
        return self._session.scalars(
            select(FactorModelValidationReportRow).where(
                FactorModelValidationReportRow.model_version_id == version_id
            )
        ).first()

    def save_validation_report(self, version_id: str, report: dict[str, Any]) -> None:
        """Store a version's §23 report (strict JSON). Written once."""
        if self._report_row(version_id) is not None:
            raise ValueError(f"version {version_id} already has a validation report")
        self._session.add(
            FactorModelValidationReportRow(
                model_version_id=version_id,
                passed=bool(report["pass"]),
                report=report,
                created_at=datetime.now(timezone.utc),
            )
        )
        self._session.flush()

    def get_validation_report(self, version_id: str) -> dict[str, Any] | None:
        row = self._report_row(version_id)
        return None if row is None else dict(row.report)

    def save_security_exposures(self, exposures: list[SecurityFactorExposure]) -> None:
        for exp in exposures:
            data = exp.model_dump(mode="json")
            row_id = f"{exp.model_version_id}:{exp.symbol}:{exp.factor_code}:{exp.effective_date}"
            existing = self._session.scalars(
                select(SecurityFactorExposureRow).where(
                    SecurityFactorExposureRow.id == row_id
                )
            ).first()
            if existing is None:
                self._session.add(
                    SecurityFactorExposureRow(
                        id=row_id,
                        model_version_id=exp.model_version_id,
                        symbol=exp.symbol,
                        factor_code=exp.factor_code,
                        effective_date=exp.effective_date,
                        payload=data,
                    )
                )
            else:
                existing.payload = data
        self._session.flush()

    def save_portfolio_exposures(self, exposures: list[PortfolioFactorExposure]) -> None:
        for exp in exposures:
            data = exp.model_dump(mode="json")
            row_id = (
                f"{exp.workspace_id}:{exp.portfolio_id}:{exp.model_version_id}:"
                f"{exp.factor_code}:{exp.effective_date}"
            )
            existing = self._session.scalars(
                select(PortfolioFactorExposureRow).where(
                    PortfolioFactorExposureRow.id == row_id
                )
            ).first()
            if existing is None:
                self._session.add(
                    PortfolioFactorExposureRow(
                        id=row_id,
                        workspace_id=exp.workspace_id,
                        portfolio_id=exp.portfolio_id,
                        model_version_id=exp.model_version_id,
                        factor_code=exp.factor_code,
                        effective_date=exp.effective_date,
                        payload=data,
                    )
                )
            else:
                existing.payload = data
        self._session.flush()
