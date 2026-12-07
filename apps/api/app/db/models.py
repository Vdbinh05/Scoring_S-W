"""SQLAlchemy 2.x relational schema for sw-api-v1.

Follows supabase-postgres-best-practices v1.1.1:
- Time-ordered UUIDv7 for externally exposed entity IDs; BIGINT GENERATED ALWAYS AS IDENTITY for high-write internal tables.
- TIMESTAMPTZ everywhere (UTC).
- NUMERIC(2,1) for nullable IELTS bands with strict CHECK [1.0..9.0] step 0.5 (never 0 / never float).
- Explicit B-tree index on EVERY foreign key column.
- Partial indexes for claimable queue items and undispatched outbox rows.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.ids import utc_now, uuid7_str

# Portable BIGINT identity PK (BIGINT GENERATED ALWAYS AS IDENTITY on Postgres; INTEGER PK on SQLite dev fallback)
BigIntIdentityPK = BigInteger().with_variant(Integer, "sqlite")

VALID_BANDS_SQL = "(1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0)"


def band_check_sql(col: str) -> str:
    return f"{col} IS NULL OR ({col} >= 1.0 AND {col} <= 9.0 AND {col} IN {VALID_BANDS_SQL})"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'admin')", name="role_valid"),
        CheckConstraint("locale IN ('en', 'vi')", name="locale_valid"),
        CheckConstraint("length(email) >= 3 AND length(email) <= 254", name="email_len"),
        CheckConstraint("length(display_name) >= 1 AND length(display_name) <= 120", name="display_name_len"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    locale: Mapped[str] = mapped_column(Text, nullable=False, default="vi")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Invitation(Base):
    __tablename__ = "invitations"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'admin')", name="role_valid"),
        Index("ix_invitations_redeemed_by_user_id", "redeemed_by_user_id"),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    code_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    assigned_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    redeemed_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_user_id", "user_id"),
        Index("ix_auth_sessions_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    csrf_token: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    user: Mapped[User] = relationship("User")


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        CheckConstraint("skill IN ('writing', 'speaking')", name="skill_valid"),
        CheckConstraint("task IN ('task1', 'task2', 'speaking_full')", name="task_valid"),
        CheckConstraint("mode IN ('daily', 'advanced', 'mock')", name="mode_valid"),
        CheckConstraint("locale IS NULL OR locale IN ('en', 'vi')", name="locale_valid"),
        CheckConstraint("length(prompt) >= 1 AND length(prompt) <= 4000", name="prompt_len"),
        CheckConstraint("length(answer) >= 1 AND length(answer) <= 30000", name="answer_len"),
        CheckConstraint("answer_code_points >= 1", name="answer_cp_positive"),
        Index("ix_submissions_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    skill: Mapped[str] = mapped_column(Text, nullable=False)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    answer_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    answer_code_points: Mapped[int] = mapped_column(Integer, nullable=False)
    consent_cloud_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    locale: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Assessment(Base):
    __tablename__ = "assessments"
    __table_args__ = (
        CheckConstraint(
            "quality IS NULL OR quality IN ('provisional', 'calibrated', 'incomplete', 'needs_human_review')",
            name="quality_valid",
        ),
        CheckConstraint(band_check_sql("overall_estimate"), name="overall_estimate_band_valid"),
        CheckConstraint(
            "NOT (quality = 'calibrated' AND version_calibration IS NULL)",
            name="calibrated_requires_calibration_version",
        ),
        Index("ix_assessments_user_id", "user_id"),
        Index("ix_assessments_submission_id", "submission_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    submission_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False
    )
    is_materialized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    quality: Mapped[str | None] = mapped_column(Text, nullable=True)
    overall_estimate: Mapped[Decimal | None] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=True)
    limitations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    version_rubric: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_protocol: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_calibration: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    materialized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    criteria_rows: Mapped[list[AssessmentCriterion]] = relationship(
        "AssessmentCriterion",
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="AssessmentCriterion.position",
    )
    evidence_rows: Mapped[list[AssessmentEvidence]] = relationship(
        "AssessmentEvidence",
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="AssessmentEvidence.position",
    )


class AssessmentCriterion(Base):
    __tablename__ = "assessment_criteria"
    __table_args__ = (
        CheckConstraint("code IN ('TR', 'TA', 'CC', 'LR', 'GRA', 'FC', 'P')", name="criterion_code_valid"),
        CheckConstraint(band_check_sql("band"), name="criterion_band_valid"),
        UniqueConstraint("assessment_id", "code", name="uq_assessment_criteria_code"),
        Index("ix_assessment_criteria_assessment_id", "assessment_id"),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    assessment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    band: Mapped[Decimal | None] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    rationale_vi: Mapped[str | None] = mapped_column(Text, nullable=True)

    assessment: Mapped[Assessment] = relationship("Assessment", back_populates="criteria_rows")


class AssessmentEvidence(Base):
    __tablename__ = "assessment_evidence"
    __table_args__ = (
        CheckConstraint("kind IN ('text', 'audio')", name="evidence_kind_valid"),
        CheckConstraint("criterion IN ('TR', 'TA', 'CC', 'LR', 'GRA', 'FC', 'P')", name="evidence_criterion_valid"),
        CheckConstraint(
            "(kind = 'text' AND quote IS NOT NULL AND start_offset IS NOT NULL AND end_offset IS NOT NULL "
            "AND start_offset >= 0 AND end_offset > start_offset) "
            "OR (kind = 'audio' AND start_ms IS NOT NULL AND end_ms IS NOT NULL "
            "AND start_ms >= 0 AND end_ms > start_ms)",
            name="evidence_offsets_valid",
        ),
        UniqueConstraint("assessment_id", "evidence_key", name="uq_assessment_evidence_key"),
        Index("ix_assessment_evidence_assessment_id", "assessment_id"),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    assessment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_key: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    criterion: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transcript_quote: Mapped[str | None] = mapped_column(Text, nullable=True)

    assessment: Mapped[Assessment] = relationship("Assessment", back_populates="evidence_rows")


class AssessmentJob(Base):
    __tablename__ = "assessment_jobs"
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'processing', 'succeeded', 'deferred', 'failed', 'cancelled')",
            name="job_state_valid",
        ),
        CheckConstraint("attempt_count >= 0 AND max_attempts >= 1", name="job_attempts_valid"),
        CheckConstraint("retry_after_seconds IS NULL OR retry_after_seconds >= 1", name="retry_after_valid"),
        Index("ix_assessment_jobs_user_id", "user_id"),
        Index("ix_assessment_jobs_assessment_id", "assessment_id"),
        Index("ix_assessment_jobs_byok_connection_id", "byok_connection_id"),
        Index(
            "ix_assessment_jobs_claimable",
            "next_attempt_at",
            "created_at",
            postgresql_where=text("state IN ('queued', 'deferred')"),
            sqlite_where=text("state IN ('queued', 'deferred')"),
        ),
        Index(
            "ix_assessment_jobs_stale_leases",
            "lease_expires_at",
            postgresql_where=text("state = 'processing'"),
            sqlite_where=text("state = 'processing'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    assessment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False
    )
    byok_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("byok_connections.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_after_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True, default=2)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconciled_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_events_job_id", "job_id"),
        Index(
            "ix_outbox_events_undispatched",
            "created_at",
            postgresql_where=text("dispatched_at IS NULL"),
            sqlite_where=text("dispatched_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessment_jobs.id", ondelete="CASCADE"), nullable=False
    )
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Dispute(Base):
    __tablename__ = "disputes"
    __table_args__ = (
        CheckConstraint(
            "criterion IS NULL OR criterion IN ('TR', 'TA', 'CC', 'LR', 'GRA', 'FC', 'P')",
            name="dispute_criterion_valid",
        ),
        CheckConstraint(
            "reference_kind IN ('self_report', 'human_same_submission', 'observable_error')",
            name="dispute_reference_kind_valid",
        ),
        CheckConstraint(
            "status IN ('new', 'unverified_dispute', 'under_investigation', 'resolved', 'rejected')",
            name="dispute_status_valid",
        ),
        CheckConstraint(
            "classification IS NULL OR classification IN ('unverified_dispute', 'same_submission_delta', 'observable_defect_triage')",
            name="dispute_classification_valid",
        ),
        CheckConstraint(band_check_sql("reported_band"), name="dispute_reported_band_valid"),
        CheckConstraint(band_check_sql("delta_vs_model"), name="dispute_delta_ignore") if False else CheckConstraint(
            "length(reason) >= 1 AND length(reason) <= 128", name="dispute_reason_len"
        ),
        CheckConstraint("length(description) >= 1 AND length(description) <= 4000", name="dispute_desc_len"),
        Index("ix_disputes_user_id", "user_id"),
        Index("ix_disputes_assessment_id", "assessment_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    assessment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False
    )
    criterion: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    reference_kind: Mapped[str] = mapped_column(Text, nullable=False)
    reported_band: Mapped[Decimal | None] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=True)
    model_band_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=True)
    delta_vs_model: Mapped[Decimal | None] = mapped_column(Numeric(3, 1, asdecimal=True), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="new")
    classification: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("user_id", "route_key", "idempotency_key", name="uq_idempotency_user_route_key"),
        Index("ix_idempotency_records_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    route_key: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ByokConnection(Base):
    __tablename__ = "byok_connections"
    __table_args__ = (
        CheckConstraint("provider IN ('azure_speech')", name="byok_provider_valid"),
        CheckConstraint("tier IN ('F0')", name="byok_tier_f0_only"),
        CheckConstraint("guaranteed_pa = false", name="byok_no_guaranteed_pa"),
        CheckConstraint("status IN ('active', 'disconnected')", name="byok_status_valid"),
        CheckConstraint("key_version >= 1", name="byok_key_version_pos"),
        UniqueConstraint("user_id", "stable_resource_key", name="uq_byok_user_resource"),
        Index("ix_byok_connections_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False, default="azure_speech")
    stable_resource_key: Mapped[str] = mapped_column(Text, nullable=False)
    region: Mapped[str] = mapped_column(Text, nullable=False)
    endpoint_host: Mapped[str] = mapped_column(Text, nullable=False)
    tier: Mapped[str] = mapped_column(Text, nullable=False, default="F0")
    shared_f0_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    guaranteed_pa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ciphertext_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    nonce_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QuotaLedger(Base):
    __tablename__ = "quota_ledgers"
    __table_args__ = (
        CheckConstraint(
            "modality_meter IN ('writing_text', 'tts_audio', 'speech_audio')",
            name="quota_modality_valid",
        ),
        CheckConstraint(
            "budget_limit >= 0 AND app_observed_usage >= 0 AND reserved_usage >= 0 "
            "AND unknown_reconcile_usage >= 0 AND active_in_flight >= 0 AND max_concurrent >= 1",
            name="quota_non_negative",
        ),
        CheckConstraint(
            "reserved_usage + unknown_reconcile_usage <= budget_limit",
            name="quota_reserved_within_budget",
        ),
        CheckConstraint("active_in_flight <= max_concurrent", name="quota_within_concurrency"),
        UniqueConstraint(
            "stable_resource_key",
            "modality_meter",
            "period_bucket",
            "user_id",
            name="uq_quota_ledger_scope",
        ),
        Index("ix_quota_ledgers_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    stable_resource_key: Mapped[str] = mapped_column(Text, nullable=False)
    modality_meter: Mapped[str] = mapped_column(Text, nullable=False)
    period_bucket: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    budget_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    app_observed_usage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reserved_usage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unknown_reconcile_usage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    provider_reported_usage: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_in_flight: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_concurrent: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    @property
    def overage_usage(self) -> int:
        total = self.app_observed_usage + self.reserved_usage + self.unknown_reconcile_usage
        return max(0, total - self.budget_limit)


class QuotaReservation(Base):
    __tablename__ = "quota_reservations"
    __table_args__ = (
        CheckConstraint("amount >= 1", name="reservation_amount_pos"),
        CheckConstraint(
            "state IN ('reserved', 'committed', 'released_pre_dispatch', 'reconcile_pending_unknown_usage', 'provider_auth_halted')",
            name="reservation_state_valid",
        ),
        Index("ix_quota_reservations_ledger_id", "ledger_id"),
        Index("ix_quota_reservations_user_id", "user_id"),
        Index("ix_quota_reservations_job_id", "job_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    ledger_id: Mapped[int] = mapped_column(
        BigIntIdentityPK, ForeignKey("quota_ledgers.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("assessment_jobs.id", ondelete="SET NULL"), nullable=True
    )
    usage_event_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, default="reserved")
    dispatch_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (
        CheckConstraint("app_observed_units >= 0", name="usage_observed_non_neg"),
        Index("ix_usage_events_ledger_id", "ledger_id"),
        Index("ix_usage_events_reservation_id", "reservation_id"),
        Index("ix_usage_events_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(
        BigIntIdentityPK, Identity(always=True), primary_key=True, autoincrement=True
    )
    usage_event_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    ledger_id: Mapped[int] = mapped_column(
        BigIntIdentityPK, ForeignKey("quota_ledgers.id", ondelete="CASCADE"), nullable=False
    )
    reservation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("quota_reservations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    modality_meter: Mapped[str] = mapped_column(Text, nullable=False)
    app_observed_units: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_reported_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
