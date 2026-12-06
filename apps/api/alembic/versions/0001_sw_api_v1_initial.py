"""Initial sw-api-v1 PostgreSQL 16 / SQLite-dev compatible schema.

Revision ID: 0001_sw_api_v1_initial
Revises: None
Create Date: 2026-12-07 03:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_sw_api_v1_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALID_BANDS = "(1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0)"


def _band_expr(col: str, dialect_name: str) -> str:
    if dialect_name == "postgresql":
        return f"{col} IS NULL OR ({col} >= 1.0 AND {col} <= 9.0 AND mod({col} * 2, 1) = 0)"
    return f"{col} IS NULL OR ({col} >= 1.0 AND {col} <= 9.0 AND {col} IN {VALID_BANDS})"


def _identity_pk(dialect_name: str) -> sa.Column:
    if dialect_name == "postgresql":
        return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True)
    return sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True)


def upgrade() -> None:
    dialect = op.get_bind().dialect.name

    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("locale", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.CheckConstraint("role IN ('user', 'admin')", name=op.f("ck_users_role_valid")),
        sa.CheckConstraint("locale IN ('en', 'vi')", name=op.f("ck_users_locale_valid")),
        sa.CheckConstraint("length(email) >= 3 AND length(email) <= 254", name=op.f("ck_users_email_len")),
        sa.CheckConstraint(
            "length(display_name) >= 1 AND length(display_name) <= 120",
            name=op.f("ck_users_display_name_len"),
        ),
    )

    op.create_table(
        "invitations",
        _identity_pk(dialect),
        sa.Column("code_sha256", sa.String(length=64), nullable=False),
        sa.Column("assigned_email", sa.Text(), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["redeemed_by_user_id"],
            ["users.id"],
            name=op.f("fk_invitations_redeemed_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("code_sha256", name=op.f("uq_invitations_code_sha256")),
        sa.CheckConstraint("role IN ('user', 'admin')", name=op.f("ck_invitations_role_valid")),
    )
    op.create_index("ix_invitations_redeemed_by_user_id", "invitations", ["redeemed_by_user_id"], unique=False)

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("csrf_token", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_auth_sessions_token_sha256")),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"], unique=False)
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"], unique=False)

    op.create_table(
        "submissions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("skill", sa.Text(), nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("answer_sha256", sa.String(length=64), nullable=False),
        sa.Column("answer_code_points", sa.Integer(), nullable=False),
        sa.Column("consent_cloud_text", sa.Boolean(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=True),
        sa.Column("locale", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_submissions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submissions")),
        sa.CheckConstraint("skill IN ('writing', 'speaking')", name=op.f("ck_submissions_skill_valid")),
        sa.CheckConstraint("task IN ('task1', 'task2', 'speaking_full')", name=op.f("ck_submissions_task_valid")),
        sa.CheckConstraint("mode IN ('daily', 'advanced', 'mock')", name=op.f("ck_submissions_mode_valid")),
        sa.CheckConstraint("locale IS NULL OR locale IN ('en', 'vi')", name=op.f("ck_submissions_locale_valid")),
        sa.CheckConstraint("length(prompt) >= 1 AND length(prompt) <= 4000", name=op.f("ck_submissions_prompt_len")),
        sa.CheckConstraint("length(answer) >= 1 AND length(answer) <= 30000", name=op.f("ck_submissions_answer_len")),
        sa.CheckConstraint("answer_code_points >= 1", name=op.f("ck_submissions_answer_cp_positive")),
    )
    op.create_index("ix_submissions_user_id", "submissions", ["user_id"], unique=False)

    op.create_table(
        "assessments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("submission_id", sa.String(length=36), nullable=False),
        sa.Column("is_materialized", sa.Boolean(), nullable=False),
        sa.Column("quality", sa.Text(), nullable=True),
        sa.Column("overall_estimate", sa.Numeric(precision=2, scale=1), nullable=True),
        sa.Column("limitations_json", sa.Text(), nullable=False),
        sa.Column("version_rubric", sa.Text(), nullable=True),
        sa.Column("version_protocol", sa.Text(), nullable=True),
        sa.Column("version_model", sa.Text(), nullable=True),
        sa.Column("version_calibration", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("materialized_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_assessments_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["submissions.id"],
            name=op.f("fk_assessments_submission_id_submissions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessments")),
        sa.CheckConstraint(
            "quality IS NULL OR quality IN ('provisional', 'calibrated', 'incomplete', 'needs_human_review')",
            name=op.f("ck_assessments_quality_valid"),
        ),
        sa.CheckConstraint(
            _band_expr("overall_estimate", dialect),
            name=op.f("ck_assessments_overall_estimate_band_valid"),
        ),
        sa.CheckConstraint(
            "NOT (quality = 'calibrated' AND version_calibration IS NULL)",
            name=op.f("ck_assessments_calibrated_requires_calibration_version"),
        ),
    )
    op.create_index("ix_assessments_user_id", "assessments", ["user_id"], unique=False)
    op.create_index("ix_assessments_submission_id", "assessments", ["submission_id"], unique=False)

    op.create_table(
        "assessment_criteria",
        _identity_pk(dialect),
        sa.Column("assessment_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("band", sa.Numeric(precision=2, scale=1), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("rationale_vi", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["assessment_id"],
            ["assessments.id"],
            name=op.f("fk_assessment_criteria_assessment_id_assessments"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("assessment_id", "code", name="uq_assessment_criteria_code"),
        sa.CheckConstraint(
            "code IN ('TR', 'TA', 'CC', 'LR', 'GRA', 'FC', 'P')",
            name=op.f("ck_assessment_criteria_criterion_code_valid"),
        ),
        sa.CheckConstraint(
            _band_expr("band", dialect),
            name=op.f("ck_assessment_criteria_criterion_band_valid"),
        ),
    )
    op.create_index("ix_assessment_criteria_assessment_id", "assessment_criteria", ["assessment_id"], unique=False)

    op.create_table(
        "assessment_evidence",
        _identity_pk(dialect),
        sa.Column("assessment_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("evidence_key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("criterion", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("start_offset", sa.Integer(), nullable=True),
        sa.Column("end_offset", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        sa.Column("transcript_quote", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["assessment_id"],
            ["assessments.id"],
            name=op.f("fk_assessment_evidence_assessment_id_assessments"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("assessment_id", "evidence_key", name="uq_assessment_evidence_key"),
        sa.CheckConstraint("kind IN ('text', 'audio')", name=op.f("ck_assessment_evidence_evidence_kind_valid")),
        sa.CheckConstraint(
            "criterion IN ('TR', 'TA', 'CC', 'LR', 'GRA', 'FC', 'P')",
            name=op.f("ck_assessment_evidence_evidence_criterion_valid"),
        ),
        sa.CheckConstraint(
            "(kind = 'text' AND quote IS NOT NULL AND start_offset IS NOT NULL AND end_offset IS NOT NULL "
            "AND start_offset >= 0 AND end_offset > start_offset) "
            "OR (kind = 'audio' AND start_ms IS NOT NULL AND end_ms IS NOT NULL "
            "AND start_ms >= 0 AND end_ms > start_ms)",
            name=op.f("ck_assessment_evidence_evidence_offsets_valid"),
        ),
    )
    op.create_index("ix_assessment_evidence_assessment_id", "assessment_evidence", ["assessment_id"], unique=False)

    op.create_table(
        "assessment_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("assessment_id", sa.String(length=36), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("reason_code", sa.Text(), nullable=True),
        sa.Column("retry_after_seconds", sa.Integer(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reconciled_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_assessment_jobs_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_id"],
            ["assessments.id"],
            name=op.f("fk_assessment_jobs_assessment_id_assessments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assessment_jobs")),
        sa.CheckConstraint(
            "state IN ('queued', 'processing', 'succeeded', 'deferred', 'failed', 'cancelled')",
            name=op.f("ck_assessment_jobs_job_state_valid"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND max_attempts >= 1",
            name=op.f("ck_assessment_jobs_job_attempts_valid"),
        ),
        sa.CheckConstraint(
            "retry_after_seconds IS NULL OR retry_after_seconds >= 1",
            name=op.f("ck_assessment_jobs_retry_after_valid"),
        ),
    )
    op.create_index("ix_assessment_jobs_user_id", "assessment_jobs", ["user_id"], unique=False)
    op.create_index("ix_assessment_jobs_assessment_id", "assessment_jobs", ["assessment_id"], unique=False)
    op.create_index(
        "ix_assessment_jobs_claimable",
        "assessment_jobs",
        ["next_attempt_at", "created_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('queued', 'deferred')"),
        sqlite_where=sa.text("state IN ('queued', 'deferred')"),
    )
    op.create_index(
        "ix_assessment_jobs_stale_leases",
        "assessment_jobs",
        ["lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("state = 'processing'"),
        sqlite_where=sa.text("state = 'processing'"),
    )

    op.create_table(
        "outbox_events",
        _identity_pk(dialect),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["assessment_jobs.id"],
            name=op.f("fk_outbox_events_job_id_assessment_jobs"),
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_outbox_events_job_id", "outbox_events", ["job_id"], unique=False)
    op.create_index(
        "ix_outbox_events_undispatched",
        "outbox_events",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("dispatched_at IS NULL"),
        sqlite_where=sa.text("dispatched_at IS NULL"),
    )

    op.create_table(
        "disputes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("assessment_id", sa.String(length=36), nullable=False),
        sa.Column("criterion", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("evidence_id", sa.Text(), nullable=True),
        sa.Column("reference_kind", sa.Text(), nullable=False),
        sa.Column("reported_band", sa.Numeric(precision=2, scale=1), nullable=True),
        sa.Column("model_band_snapshot", sa.Numeric(precision=2, scale=1), nullable=True),
        sa.Column("delta_vs_model", sa.Numeric(precision=3, scale=1), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("classification", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_disputes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_id"],
            ["assessments.id"],
            name=op.f("fk_disputes_assessment_id_assessments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_disputes")),
        sa.CheckConstraint(
            "criterion IS NULL OR criterion IN ('TR', 'TA', 'CC', 'LR', 'GRA', 'FC', 'P')",
            name=op.f("ck_disputes_dispute_criterion_valid"),
        ),
        sa.CheckConstraint(
            "reference_kind IN ('self_report', 'human_same_submission', 'observable_error')",
            name=op.f("ck_disputes_dispute_reference_kind_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('new', 'unverified_dispute', 'under_investigation', 'resolved', 'rejected')",
            name=op.f("ck_disputes_dispute_status_valid"),
        ),
        sa.CheckConstraint(
            "classification IS NULL OR classification IN ('unverified_dispute', 'same_submission_delta', 'observable_defect_triage')",
            name=op.f("ck_disputes_dispute_classification_valid"),
        ),
        sa.CheckConstraint(
            _band_expr("reported_band", dialect),
            name=op.f("ck_disputes_dispute_reported_band_valid"),
        ),
        sa.CheckConstraint(
            "length(reason) >= 1 AND length(reason) <= 128",
            name=op.f("ck_disputes_dispute_reason_len"),
        ),
        sa.CheckConstraint(
            "length(description) >= 1 AND length(description) <= 4000",
            name=op.f("ck_disputes_dispute_desc_len"),
        ),
    )
    op.create_index("ix_disputes_user_id", "disputes", ["user_id"], unique=False)
    op.create_index("ix_disputes_assessment_id", "disputes", ["assessment_id"], unique=False)

    op.create_table(
        "idempotency_records",
        _identity_pk(dialect),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("route_key", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("request_sha256", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("response_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_idempotency_records_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("user_id", "route_key", "idempotency_key", name="uq_idempotency_user_route_key"),
    )
    op.create_index("ix_idempotency_records_user_id", "idempotency_records", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_table("disputes")
    op.drop_table("outbox_events")
    op.drop_table("assessment_jobs")
    op.drop_table("assessment_evidence")
    op.drop_table("assessment_criteria")
    op.drop_table("assessments")
    op.drop_table("submissions")
    op.drop_table("auth_sessions")
    op.drop_table("invitations")
    op.drop_table("users")
