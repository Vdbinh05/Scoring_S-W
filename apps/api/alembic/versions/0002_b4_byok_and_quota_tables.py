"""Milestone B4 BYOK AES-256-GCM vault and atomic quota/reconciliation tables.

Revision ID: 0002_b4_byok_and_quota_tables
Revises: 0001_sw_api_v1_initial
Create Date: 2026-12-07 03:58:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_b4_byok_and_quota_tables"
down_revision: str | None = "0001_sw_api_v1_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _identity_pk(dialect_name: str) -> sa.Column:
    if dialect_name == "postgresql":
        return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True)
    return sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True)


def _fk_bigint_type(dialect_name: str) -> sa.types.TypeEngine[int]:
    return sa.BigInteger() if dialect_name == "postgresql" else sa.Integer()


def upgrade() -> None:
    dialect = op.get_bind().dialect.name

    op.create_table(
        "byok_connections",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("stable_resource_key", sa.Text(), nullable=False),
        sa.Column("region", sa.Text(), nullable=False),
        sa.Column("endpoint_host", sa.Text(), nullable=False),
        sa.Column("tier", sa.Text(), nullable=False),
        sa.Column("shared_f0_opt_in", sa.Boolean(), nullable=False),
        sa.Column("guaranteed_pa", sa.Boolean(), nullable=False),
        sa.Column("ciphertext_b64", sa.Text(), nullable=True),
        sa.Column("nonce_b64", sa.Text(), nullable=True),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_byok_connections_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_byok_connections")),
        sa.UniqueConstraint("user_id", "stable_resource_key", name="uq_byok_user_resource"),
        sa.CheckConstraint("provider IN ('azure_speech')", name=op.f("ck_byok_connections_byok_provider_valid")),
        sa.CheckConstraint("tier IN ('F0')", name=op.f("ck_byok_connections_byok_tier_f0_only")),
        sa.CheckConstraint("guaranteed_pa = false", name=op.f("ck_byok_connections_byok_no_guaranteed_pa")),
        sa.CheckConstraint(
            "status IN ('active', 'disconnected')",
            name=op.f("ck_byok_connections_byok_status_valid"),
        ),
        sa.CheckConstraint("key_version >= 1", name=op.f("ck_byok_connections_byok_key_version_pos")),
    )
    op.create_index("ix_byok_connections_user_id", "byok_connections", ["user_id"], unique=False)

    op.add_column("assessment_jobs", sa.Column("byok_connection_id", sa.String(length=36), nullable=True))
    op.create_index(
        "ix_assessment_jobs_byok_connection_id",
        "assessment_jobs",
        ["byok_connection_id"],
        unique=False,
    )
    if dialect == "postgresql":
        op.create_foreign_key(
            op.f("fk_assessment_jobs_byok_connection_id_byok_connections"),
            "assessment_jobs",
            "byok_connections",
            ["byok_connection_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "quota_ledgers",
        _identity_pk(dialect),
        sa.Column("stable_resource_key", sa.Text(), nullable=False),
        sa.Column("modality_meter", sa.Text(), nullable=False),
        sa.Column("period_bucket", sa.Text(), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("budget_limit", sa.Integer(), nullable=False),
        sa.Column("app_observed_usage", sa.Integer(), nullable=False),
        sa.Column("reserved_usage", sa.Integer(), nullable=False),
        sa.Column("unknown_reconcile_usage", sa.Integer(), nullable=False),
        sa.Column("provider_reported_usage", sa.Integer(), nullable=True),
        sa.Column("active_in_flight", sa.Integer(), nullable=False),
        sa.Column("max_concurrent", sa.Integer(), nullable=False),
        sa.Column("reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_quota_ledgers_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "stable_resource_key",
            "modality_meter",
            "period_bucket",
            "user_id",
            name="uq_quota_ledger_scope",
        ),
        sa.CheckConstraint(
            "modality_meter IN ('writing_text', 'tts_audio', 'speech_audio')",
            name=op.f("ck_quota_ledgers_quota_modality_valid"),
        ),
        sa.CheckConstraint(
            "budget_limit >= 0 AND app_observed_usage >= 0 AND reserved_usage >= 0 "
            "AND unknown_reconcile_usage >= 0 AND active_in_flight >= 0 AND max_concurrent >= 1",
            name=op.f("ck_quota_ledgers_quota_non_negative"),
        ),
        sa.CheckConstraint(
            "app_observed_usage + reserved_usage + unknown_reconcile_usage <= budget_limit",
            name=op.f("ck_quota_ledgers_quota_within_budget"),
        ),
        sa.CheckConstraint(
            "active_in_flight <= max_concurrent",
            name=op.f("ck_quota_ledgers_quota_within_concurrency"),
        ),
    )
    op.create_index("ix_quota_ledgers_user_id", "quota_ledgers", ["user_id"], unique=False)

    op.create_table(
        "quota_reservations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("ledger_id", _fk_bigint_type(dialect), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("usage_event_key", sa.String(length=128), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("dispatch_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["ledger_id"],
            ["quota_ledgers.id"],
            name=op.f("fk_quota_reservations_ledger_id_quota_ledgers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_quota_reservations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["assessment_jobs.id"],
            name=op.f("fk_quota_reservations_job_id_assessment_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quota_reservations")),
        sa.UniqueConstraint("usage_event_key", name=op.f("uq_quota_reservations_usage_event_key")),
        sa.CheckConstraint("amount >= 1", name=op.f("ck_quota_reservations_reservation_amount_pos")),
        sa.CheckConstraint(
            "state IN ('reserved', 'committed', 'released_pre_dispatch', 'reconcile_pending_unknown_usage', 'provider_auth_halted')",
            name=op.f("ck_quota_reservations_reservation_state_valid"),
        ),
    )
    op.create_index("ix_quota_reservations_ledger_id", "quota_reservations", ["ledger_id"], unique=False)
    op.create_index("ix_quota_reservations_user_id", "quota_reservations", ["user_id"], unique=False)
    op.create_index("ix_quota_reservations_job_id", "quota_reservations", ["job_id"], unique=False)

    op.create_table(
        "usage_events",
        _identity_pk(dialect),
        sa.Column("usage_event_id", sa.String(length=128), nullable=False),
        sa.Column("ledger_id", _fk_bigint_type(dialect), nullable=False),
        sa.Column("reservation_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("modality_meter", sa.Text(), nullable=False),
        sa.Column("app_observed_units", sa.Integer(), nullable=False),
        sa.Column("provider_reported_units", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["ledger_id"],
            ["quota_ledgers.id"],
            name=op.f("fk_usage_events_ledger_id_quota_ledgers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reservation_id"],
            ["quota_reservations.id"],
            name=op.f("fk_usage_events_reservation_id_quota_reservations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_usage_events_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("usage_event_id", name=op.f("uq_usage_events_usage_event_id")),
        sa.CheckConstraint("app_observed_units >= 0", name=op.f("ck_usage_events_usage_observed_non_neg")),
    )
    op.create_index("ix_usage_events_ledger_id", "usage_events", ["ledger_id"], unique=False)
    op.create_index("ix_usage_events_reservation_id", "usage_events", ["reservation_id"], unique=False)
    op.create_index("ix_usage_events_user_id", "usage_events", ["user_id"], unique=False)


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.drop_table("usage_events")
    op.drop_table("quota_reservations")
    op.drop_table("quota_ledgers")
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("fk_assessment_jobs_byok_connection_id_byok_connections"),
            "assessment_jobs",
            type_="foreignkey",
        )
    op.drop_index("ix_assessment_jobs_byok_connection_id", table_name="assessment_jobs")
    op.drop_column("assessment_jobs", "byok_connection_id")
    op.drop_table("byok_connections")
