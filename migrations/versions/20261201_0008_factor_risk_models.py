"""Factor intelligence Batch 2: risk-model estimate tables.

Factor returns with per-day diagnostics, factor covariance, security specific
risk, security residuals and §23 validation reports, each keyed by the
FactorModelVersion (risk version) it belongs to. Only adds tables.

Revision ID: 20261201_0008
Revises: 20260721_0007
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261201_0008"
down_revision: str | None = "20260721_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _version_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["model_version_id"], ["factor_model_versions.id"], ondelete="CASCADE"
    )


def upgrade() -> None:
    op.create_table(
        "factor_returns",
        sa.Column("pk", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_version_id", sa.String(length=64), nullable=False),
        sa.Column("date", sa.String(length=16), nullable=False),
        sa.Column("factor_returns", sa.JSON(), nullable=False),
        sa.Column("standard_errors", sa.JSON(), nullable=False),
        sa.Column("t_statistics", sa.JSON(), nullable=False),
        sa.Column("observation_count", sa.Integer(), nullable=False),
        sa.Column("r_squared", sa.Float(), nullable=True),
        sa.Column("condition_number", sa.Float(), nullable=True),
        sa.Column("clipped_count", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Boolean(), nullable=False),
        sa.Column("skip_reason", sa.Text(), nullable=True),
        _version_fk(),
        sa.PrimaryKeyConstraint("pk"),
        sa.UniqueConstraint("model_version_id", "date", name="uq_factor_returns_version_date"),
    )
    op.create_table(
        "factor_covariances",
        sa.Column("pk", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_version_id", sa.String(length=64), nullable=False),
        sa.Column("factor_codes", sa.JSON(), nullable=False),
        sa.Column("matrix", sa.JSON(), nullable=False),
        sa.Column("observation_count", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        _version_fk(),
        sa.PrimaryKeyConstraint("pk"),
        sa.UniqueConstraint("model_version_id"),
    )
    op.create_table(
        "security_specific_risks",
        sa.Column("pk", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_version_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("observation_count", sa.Integer(), nullable=False),
        sa.Column("specific_variance", sa.Float(), nullable=True),
        sa.Column("specific_volatility", sa.Float(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        _version_fk(),
        sa.PrimaryKeyConstraint("pk"),
        sa.UniqueConstraint(
            "model_version_id", "symbol", name="uq_security_specific_risks_version_symbol"
        ),
    )
    op.create_table(
        "security_residuals",
        sa.Column("pk", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_version_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("observation_count", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        _version_fk(),
        sa.PrimaryKeyConstraint("pk"),
        sa.UniqueConstraint(
            "model_version_id", "symbol", name="uq_security_residuals_version_symbol"
        ),
    )
    op.create_table(
        "factor_model_validation_reports",
        sa.Column("pk", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_version_id", sa.String(length=64), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        _version_fk(),
        sa.PrimaryKeyConstraint("pk"),
        sa.UniqueConstraint("model_version_id"),
    )


def downgrade() -> None:
    op.drop_table("factor_model_validation_reports")
    op.drop_table("security_residuals")
    op.drop_table("security_specific_risks")
    op.drop_table("factor_covariances")
    op.drop_table("factor_returns")
