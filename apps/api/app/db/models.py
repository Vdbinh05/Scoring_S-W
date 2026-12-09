"""SQLAlchemy 2.x relational schema for sw-api-v1.

Follows supabase-postgres-best-practices v1.1.1:
- Time-ordered UUIDv7 for externally exposed entity IDs; BIGINT GENERATED ALWAYS AS IDENTITY for high-write internal tables.
- TIMESTAMPTZ everywhere (UTC).
- NUMERIC(2,1) for nullable IELTS bands with strict CHECK [1.0..9.0] step 0.5 (never 0 / never float).
- Explicit B-tree index on EVERY foreign key column.
- Partial indexes for claimable queue items and undispatched outbox rows.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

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
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.ids import utc_now, uuid7_str

# Portable BIGINT identity PK (BIGINT GENERATED ALWAYS AS IDENTITY on Postgres; INTEGER PK on SQLite dev fallback)
BigIntIdentityPK = BigInteger().with_variant(Integer, "sqlite")


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC DateTime column type across PostgreSQL TIMESTAMPTZ and SQLite.

    Rejects non-datetime values rather than blindly appending timezone strings to unknown values,
    normalizes aware datetimes to UTC on bind, and always returns timezone-aware UTC `datetime`
    instances on load (including after SQLite session expire/reload).
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"UTCDateTime requires a datetime instance, got {type(value).__name__}")
        if value.tzinfo is not None and value.utcoffset() is not None:
            utc_dt = value.astimezone(UTC)
        else:
            utc_dt = value.replace(tzinfo=UTC)
        if dialect.name == "sqlite":
            return utc_dt.replace(tzinfo=None)
        return utc_dt

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"UTCDateTime loaded unexpected value of type {type(value).__name__}")
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

VALID_BANDS_SQL = "(1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0)"
VALID_MODALITY_METERS_SQL = "('writing_text', 'tts_audio', 'speech_audio', 'speech_stt_audio', 'speech_pa_audio')"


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
        CheckConstraint(
            "task IN ('task1', 'task2', 'part1', 'part2', 'part3', 'speaking_full')",
            name="task_valid",
        ),
        CheckConstraint("mode IN ('daily', 'advanced', 'mock')", name="mode_valid"),
        CheckConstraint("locale IS NULL OR locale IN ('en', 'vi')", name="locale_valid"),
        CheckConstraint(
            "module IS NULL OR module IN ('academic', 'general_training')",
            name="submission_module_valid",
        ),
        CheckConstraint(
            "assessment_scope IS NULL OR assessment_scope IN ('single_question', 'single_part', 'full_task', 'full_speaking')",
            name="submission_assessment_scope_valid",
        ),
        CheckConstraint(
            "question_source IS NULL OR question_source IN ('catalog', 'custom_saved', 'custom_inline')",
            name="submission_question_source_valid",
        ),
        CheckConstraint("length(prompt) >= 1 AND length(prompt) <= 4000", name="prompt_len"),
        CheckConstraint("length(answer) >= 1 AND length(answer) <= 30000", name="answer_len"),
        CheckConstraint("answer_code_points >= 1", name="answer_cp_positive"),
        Index("ix_submissions_user_id", "user_id"),
        Index("ix_submissions_visual_asset_id", "visual_asset_id"),
        Index("ix_submissions_byok_connection_id", "byok_connection_id"),
        Index("ix_submissions_custom_question_id", "custom_question_id"),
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
    module: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_subtype: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    gt_letter_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    stimulus_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_stimulus_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_asset_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("writing_visual_assets.id", ondelete="SET NULL"), nullable=True
    )
    structured_visual_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    speaking_parts_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_cloud_image: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_cloud_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    byok_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("byok_connections.id", ondelete="SET NULL"), nullable=True
    )
    session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    assessment_scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    question_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_question_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("user_questions.id", ondelete="SET NULL"), nullable=True
    )
    question_item_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    speaking_transcript_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_grounding_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_source_evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_runs_json: Mapped[str | None] = mapped_column(Text, nullable=True)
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
        Index("ix_assessment_evidence_audio_artifact_id", "audio_artifact_id"),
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
    audio_artifact_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("speaking_audio_artifacts.id", ondelete="SET NULL"), nullable=True
    )
    part: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_model_version: Mapped[str | None] = mapped_column(Text, nullable=True)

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
            "created_at",
            "next_attempt_at",
            postgresql_where=text("state = 'queued' OR (state = 'deferred' AND next_attempt_at IS NOT NULL)"),
            sqlite_where=text("state = 'queued' OR (state = 'deferred' AND next_attempt_at IS NOT NULL)"),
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
    pipeline_stage: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    asr_status: Mapped[str] = mapped_column(Text, nullable=False, default="not_applicable")
    pa_status: Mapped[str] = mapped_column(Text, nullable=False, default="not_applicable")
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
        CheckConstraint(band_check_sql("model_band_snapshot"), name="dispute_model_band_snapshot_valid"),
        CheckConstraint("length(reason) >= 1 AND length(reason) <= 128", name="dispute_reason_len"),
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
    f0_tier_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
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
            f"modality_meter IN {VALID_MODALITY_METERS_SQL}",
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
        CheckConstraint(
            f"modality_meter IN {VALID_MODALITY_METERS_SQL}",
            name="usage_modality_valid",
        ),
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


class UserPreference(Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint("preferred_locale IN ('en', 'vi')", name="user_pref_locale_valid"),
        Index("ix_user_preferences_user_id", "user_id"),
    )

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    default_cloud_text_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_cloud_image_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_cloud_audio_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    preferred_locale: Mapped[str] = mapped_column(Text, nullable=False, default="vi")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class WritingVisualAsset(Base):
    __tablename__ = "writing_visual_assets"
    __table_args__ = (
        CheckConstraint(
            "media_type IN ('image/png', 'image/jpeg', 'image/webp')",
            name="visual_asset_media_valid",
        ),
        CheckConstraint(
            "byte_length >= 1 AND byte_length <= 20971520",
            name="visual_asset_bytes_valid",
        ),
        CheckConstraint(
            "width_px >= 1 AND width_px <= 8192 AND height_px >= 1 AND height_px <= 8192",
            name="visual_asset_dims_valid",
        ),
        CheckConstraint(
            "stimulus_kind IN ('bar_chart', 'line_graph', 'pie_chart', 'table', 'map', 'process_diagram', 'mixed_chart')",
            name="visual_asset_stimulus_valid",
        ),
        Index("ix_writing_visual_assets_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    byte_length: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    width_px: Mapped[int] = mapped_column(Integer, nullable=False)
    height_px: Mapped[int] = mapped_column(Integer, nullable=False)
    stimulus_kind: Mapped[str] = mapped_column(Text, nullable=False)
    retention_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class SpeakingAudioArtifact(Base):
    __tablename__ = "speaking_audio_artifacts"
    __table_args__ = (
        CheckConstraint("part IN ('part1', 'part2', 'part3')", name="audio_artifact_part_valid"),
        CheckConstraint(
            "source_recording IN ('microphone_live', 'file_upload', 'synthetic_fixture')",
            name="audio_artifact_source_valid",
        ),
        CheckConstraint(
            "media_type IN ('audio/wav', 'audio/ogg', 'audio/webm', 'audio/flac', 'audio/mpeg')",
            name="audio_artifact_media_valid",
        ),
        CheckConstraint(
            "byte_length >= 1 AND byte_length <= 52428800",
            name="audio_artifact_bytes_valid",
        ),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 1", name="audio_artifact_duration_pos"),
        CheckConstraint(
            "pa_mode_supported IN ('short_rest', 'chunked_unscripted_rest_gated', 'ineligible')",
            name="audio_artifact_pa_mode_valid",
        ),
        Index("ix_speaking_audio_artifacts_user_id", "user_id"),
        Index("ix_speaking_audio_artifacts_custom_question_id", "custom_question_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    part: Mapped[str] = mapped_column(Text, nullable=False)
    question_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    question_version: Mapped[str] = mapped_column(Text, nullable=False, default="v1")
    source_recording: Mapped[str] = mapped_column(Text, nullable=False, default="file_upload")
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    codec_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    byte_length: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sample_rate_hz: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pa_short_audio_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pa_mode_supported: Mapped[str] = mapped_column(Text, nullable=False, default="ineligible")
    pa_ineligible_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_question_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("user_questions.id", ondelete="SET NULL"), nullable=True
    )
    question_item_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    question_text_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    single_question_binding_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    retention_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class UserQuestion(Base):
    __tablename__ = "user_questions"
    __table_args__ = (
        CheckConstraint(
            "title IS NULL OR (length(title) >= 1 AND length(title) <= 200)",
            name="uq_title_len",
        ),
        CheckConstraint("skill IN ('writing', 'speaking')", name="uq_skill_valid"),
        CheckConstraint(
            "task IN ('task1', 'task2', 'part1', 'part2', 'part3', 'speaking_full')",
            name="uq_task_valid",
        ),
        CheckConstraint(
            "module IS NULL OR module IN ('academic', 'general_training')",
            name="uq_module_valid",
        ),
        CheckConstraint("length(prompt) >= 1 AND length(prompt) <= 4000", name="uq_prompt_len"),
        CheckConstraint(
            "stimulus_source IS NULL OR stimulus_source IN ('none', 'approved_dataset', 'private_upload', 'structured_inline')",
            name="uq_stimulus_source_valid",
        ),
        CheckConstraint("version_num >= 1", name="uq_version_num_pos"),
        Index("ix_user_questions_user_id", "user_id"),
        Index("ix_user_questions_user_skill_task_archived", "user_id", "skill", "task", "is_archived"),
        Index("ix_user_questions_visual_asset_id", "visual_asset_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    skill: Mapped[str] = mapped_column(Text, nullable=False)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    module: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_subtype: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    gt_letter_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    stimulus_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_stimulus_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_asset_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("writing_visual_assets.id", ondelete="SET NULL"), nullable=True
    )
    structured_visual_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    speaking_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    provenance: Mapped[str] = mapped_column(Text, nullable=False, default="user_custom")
    version_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class WritingComposite(Base):
    __tablename__ = "writing_composites"
    __table_args__ = (
        CheckConstraint("module IN ('academic', 'general_training')", name="writing_comp_module_valid"),
        CheckConstraint("quality IN ('provisional', 'calibrated')", name="writing_comp_quality_valid"),
        CheckConstraint(band_check_sql("task1_band"), name="writing_comp_t1_band_valid"),
        CheckConstraint(band_check_sql("task2_band"), name="writing_comp_t2_band_valid"),
        CheckConstraint(band_check_sql("writing_band_estimate"), name="writing_comp_est_band_valid"),
        UniqueConstraint(
            "user_id",
            "task1_assessment_id",
            "task2_assessment_id",
            name="uq_writing_composites_pair",
        ),
        Index("ix_writing_composites_user_id", "user_id"),
        Index("ix_writing_composites_task1_assessment_id", "task1_assessment_id"),
        Index("ix_writing_composites_task2_assessment_id", "task2_assessment_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    module: Mapped[str] = mapped_column(Text, nullable=False)
    session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    rounding_version: Mapped[str] = mapped_column(Text, nullable=False, default="sw-rounding-v1")
    weight_policy: Mapped[str] = mapped_column(Text, nullable=False, default="sw-writing-1to2-v1")
    task1_assessment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False
    )
    task2_assessment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False
    )
    task1_band: Mapped[Decimal] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=False)
    task2_band: Mapped[Decimal] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=False)
    writing_band_estimate: Mapped[Decimal] = mapped_column(Numeric(2, 1, asdecimal=True), nullable=False)
    quality: Mapped[str] = mapped_column(Text, nullable=False)
    limitations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class PrivacyReceipt(Base):
    __tablename__ = "privacy_receipts"
    __table_args__ = (
        CheckConstraint(
            "receipt_kind IN ('export', 'delete', 'media_delete_compensation')",
            name="privacy_receipt_kind_valid",
        ),
        Index("ix_privacy_receipts_user_id_sha256", "user_id_sha256"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7_str)
    user_id_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    receipt_kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
