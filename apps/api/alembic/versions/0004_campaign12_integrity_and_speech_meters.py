"""Campaign 12 schema integrity, claimable partial index, SQLite BYOK FK parity, and STT/PA modality meters.

Revision ID: 0004_campaign12_integrity_and_speech_meters
Revises: 0003_quota_overage_decouple
Create Date: 2026-12-08 15:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_campaign12_integrity_and_speech_meters"
down_revision: str | None = "0003_quota_overage_decouple"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALID_BANDS = "(1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0)"
OLD_MODALITY_METERS = "('writing_text', 'tts_audio', 'speech_audio')"
NEW_MODALITY_METERS = "('writing_text', 'tts_audio', 'speech_audio', 'speech_stt_audio', 'speech_pa_audio')"
NEW_CLAIMABLE_WHERE = "state = 'queued' OR (state = 'deferred' AND next_attempt_at IS NOT NULL)"
OLD_CLAIMABLE_WHERE = "state IN ('queued', 'deferred')"


def _band_expr(col: str, dialect_name: str) -> str:
    if dialect_name == "postgresql":
        return f"{col} IS NULL OR ({col} >= 1.0 AND {col} <= 9.0 AND mod({col} * 2, 1) = 0)"
    return f"{col} IS NULL OR ({col} >= 1.0 AND {col} <= 9.0 AND {col} IN {VALID_BANDS})"


def upgrade() -> None:
    dialect = op.get_bind().dialect.name

    # 0. Ensure PostgreSQL `alembic_version.version_num` accepts 43-char revision ID even in `--sql` incremental DDL (`C13-BE-01`)
    if dialect == "postgresql":
        op.alter_column(
            "alembic_version",
            "version_num",
            existing_type=sa.String(32),
            type_=sa.String(128),
            existing_nullable=False,
        )

    # 1. Refine claimable partial index (excluding parked config holds) + add SQLite BYOK FK parity (`BE-12-012`, `BE-12-014`)
    if dialect == "postgresql":
        op.drop_index("ix_assessment_jobs_claimable", table_name="assessment_jobs")
        op.create_index(
            "ix_assessment_jobs_claimable",
            "assessment_jobs",
            ["created_at", "next_attempt_at"],
            unique=False,
            postgresql_where=sa.text(NEW_CLAIMABLE_WHERE),
            sqlite_where=sa.text(NEW_CLAIMABLE_WHERE),
        )
    else:
        op.drop_index("ix_assessment_jobs_claimable", table_name="assessment_jobs")
        op.drop_index("ix_assessment_jobs_stale_leases", table_name="assessment_jobs")
        with op.batch_alter_table("assessment_jobs", recreate="always") as batch_op:
            batch_op.create_foreign_key(
                op.f("fk_assessment_jobs_byok_connection_id_byok_connections"),
                "byok_connections",
                ["byok_connection_id"],
                ["id"],
                ondelete="SET NULL",
            )
        op.create_index(
            "ix_assessment_jobs_claimable",
            "assessment_jobs",
            ["created_at", "next_attempt_at"],
            unique=False,
            postgresql_where=sa.text(NEW_CLAIMABLE_WHERE),
            sqlite_where=sa.text(NEW_CLAIMABLE_WHERE),
        )
        op.create_index(
            "ix_assessment_jobs_stale_leases",
            "assessment_jobs",
            ["lease_expires_at"],
            unique=False,
            postgresql_where=sa.text("state = 'processing'"),
            sqlite_where=sa.text("state = 'processing'"),
        )

    # 2. Enforce half-band CHECK constraint on `disputes.model_band_snapshot` (`BE-12-014`)
    if dialect == "postgresql":
        op.create_check_constraint(
            op.f("ck_disputes_dispute_model_band_snapshot_valid"),
            "disputes",
            _band_expr("model_band_snapshot", dialect),
        )
    else:
        with op.batch_alter_table("disputes", recreate="always") as batch_op:
            batch_op.create_check_constraint(
                op.f("ck_disputes_dispute_model_band_snapshot_valid"),
                _band_expr("model_band_snapshot", dialect),
            )

    # 3. Expand `quota_ledgers.modality_meter` to separate `speech_stt_audio` and `speech_pa_audio` (`BE-12-014`, `BE-12-022`)
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("ck_quota_ledgers_quota_modality_valid"),
            "quota_ledgers",
            type_="check",
        )
        op.create_check_constraint(
            op.f("ck_quota_ledgers_quota_modality_valid"),
            "quota_ledgers",
            f"modality_meter IN {NEW_MODALITY_METERS}",
        )
    else:
        with op.batch_alter_table("quota_ledgers", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("ck_quota_ledgers_quota_modality_valid"),
                type_="check",
            )
            batch_op.create_check_constraint(
                op.f("ck_quota_ledgers_quota_modality_valid"),
                f"modality_meter IN {NEW_MODALITY_METERS}",
            )

    # 4. Enforce `usage_events.modality_meter` CHECK constraint (`BE-12-014`)
    if dialect == "postgresql":
        op.create_check_constraint(
            op.f("ck_usage_events_usage_modality_valid"),
            "usage_events",
            f"modality_meter IN {NEW_MODALITY_METERS}",
        )
    else:
        with op.batch_alter_table("usage_events", recreate="always") as batch_op:
            batch_op.create_check_constraint(
                op.f("ck_usage_events_usage_modality_valid"),
                f"modality_meter IN {NEW_MODALITY_METERS}",
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name

    # Remove rows using Campaign 12 speech meters before narrowing `quota_modality_valid` (`CHAL-12-B-01`).
    # Decoupled overage (`app_observed_usage > budget_limit`) is preserved untouched across `0004 -> 0003` (`C20-A-03`).
    op.execute(
        sa.text(
            "DELETE FROM usage_events "
            "WHERE modality_meter IN ('speech_stt_audio', 'speech_pa_audio') "
            "OR ledger_id IN (SELECT id FROM quota_ledgers WHERE modality_meter IN ('speech_stt_audio', 'speech_pa_audio'))"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM quota_reservations "
            "WHERE ledger_id IN (SELECT id FROM quota_ledgers WHERE modality_meter IN ('speech_stt_audio', 'speech_pa_audio'))"
        )
    )
    op.execute(
        sa.text("DELETE FROM quota_ledgers WHERE modality_meter IN ('speech_stt_audio', 'speech_pa_audio')")
    )

    if dialect == "postgresql":
        op.drop_constraint(
            op.f("ck_usage_events_usage_modality_valid"),
            "usage_events",
            type_="check",
        )
    else:
        with op.batch_alter_table("usage_events", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("ck_usage_events_usage_modality_valid"),
                type_="check",
            )

    if dialect == "postgresql":
        op.drop_constraint(
            op.f("ck_quota_ledgers_quota_modality_valid"),
            "quota_ledgers",
            type_="check",
        )
        op.create_check_constraint(
            op.f("ck_quota_ledgers_quota_modality_valid"),
            "quota_ledgers",
            f"modality_meter IN {OLD_MODALITY_METERS}",
        )
    else:
        with op.batch_alter_table("quota_ledgers", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("ck_quota_ledgers_quota_modality_valid"),
                type_="check",
            )
            batch_op.create_check_constraint(
                op.f("ck_quota_ledgers_quota_modality_valid"),
                f"modality_meter IN {OLD_MODALITY_METERS}",
            )

    if dialect == "postgresql":
        op.drop_constraint(
            op.f("ck_disputes_dispute_model_band_snapshot_valid"),
            "disputes",
            type_="check",
        )
    else:
        with op.batch_alter_table("disputes", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("ck_disputes_dispute_model_band_snapshot_valid"),
                type_="check",
            )

    if dialect == "postgresql":
        op.drop_index("ix_assessment_jobs_claimable", table_name="assessment_jobs")
        op.create_index(
            "ix_assessment_jobs_claimable",
            "assessment_jobs",
            ["next_attempt_at", "created_at"],
            unique=False,
            postgresql_where=sa.text(OLD_CLAIMABLE_WHERE),
            sqlite_where=sa.text(OLD_CLAIMABLE_WHERE),
        )
    else:
        op.drop_index("ix_assessment_jobs_claimable", table_name="assessment_jobs")
        op.drop_index("ix_assessment_jobs_stale_leases", table_name="assessment_jobs")
        with op.batch_alter_table("assessment_jobs", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("fk_assessment_jobs_byok_connection_id_byok_connections"),
                type_="foreignkey",
            )
        op.create_index(
            "ix_assessment_jobs_claimable",
            "assessment_jobs",
            ["next_attempt_at", "created_at"],
            unique=False,
            postgresql_where=sa.text(OLD_CLAIMABLE_WHERE),
            sqlite_where=sa.text(OLD_CLAIMABLE_WHERE),
        )
        op.create_index(
            "ix_assessment_jobs_stale_leases",
            "assessment_jobs",
            ["lease_expires_at"],
            unique=False,
            postgresql_where=sa.text("state = 'processing'"),
            sqlite_where=sa.text("state = 'processing'"),
        )
