"""sw-api-v2 verticals: preferences, private visual/audio artifacts, writing composites, privacy receipts, and v2 columns.

Revision ID: 0005_sw_api_v2_verticals
Revises: 0004_campaign12_integrity_and_speech_meters
Create Date: 2026-12-08 21:30:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0005_sw_api_v2_verticals"
down_revision: str | None = "0004_campaign12_integrity_and_speech_meters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALID_BANDS = "(1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0)"
OLD_TASKS = "('task1', 'task2', 'speaking_full')"
NEW_TASKS = "('task1', 'task2', 'part1', 'part2', 'part3', 'speaking_full')"
CLAIMABLE_WHERE = "state = 'queued' OR (state = 'deferred' AND next_attempt_at IS NOT NULL)"


def _band_expr(col: str, dialect_name: str, *, allow_null: bool = False) -> str:
    if dialect_name == "postgresql":
        core = f"({col} >= 1.0 AND {col} <= 9.0 AND mod({col} * 2, 1) = 0)"
    else:
        core = f"({col} >= 1.0 AND {col} <= 9.0 AND {col} IN {VALID_BANDS})"
    return f"{col} IS NULL OR {core}" if allow_null else core


def upgrade() -> None:
    dialect = op.get_bind().dialect.name

    # 1. New sw-api-v2 tables
    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("default_cloud_text_consent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_cloud_image_consent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_cloud_audio_consent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("preferred_locale", sa.Text(), nullable=False, server_default="vi"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_preferences_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_preferences")),
        sa.CheckConstraint(
            "preferred_locale IN ('en', 'vi')",
            name=op.f("ck_user_preferences_user_pref_locale_valid"),
        ),
    )
    op.create_index("ix_user_preferences_user_id", "user_preferences", ["user_id"], unique=False)

    op.create_table(
        "writing_visual_assets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("byte_length", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("width_px", sa.Integer(), nullable=False),
        sa.Column("height_px", sa.Integer(), nullable=False),
        sa.Column("stimulus_kind", sa.Text(), nullable=False),
        sa.Column("retention_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_writing_visual_assets_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_writing_visual_assets")),
        sa.UniqueConstraint("object_key", name=op.f("uq_writing_visual_assets_object_key")),
        sa.CheckConstraint(
            "media_type IN ('image/png', 'image/jpeg', 'image/webp')",
            name=op.f("ck_writing_visual_assets_visual_asset_media_valid"),
        ),
        sa.CheckConstraint(
            "byte_length >= 1 AND byte_length <= 20971520",
            name=op.f("ck_writing_visual_assets_visual_asset_bytes_valid"),
        ),
        sa.CheckConstraint(
            "width_px >= 1 AND width_px <= 8192 AND height_px >= 1 AND height_px <= 8192",
            name=op.f("ck_writing_visual_assets_visual_asset_dims_valid"),
        ),
        sa.CheckConstraint(
            "stimulus_kind IN ('bar_chart', 'line_graph', 'pie_chart', 'table', 'map', 'process_diagram', 'mixed_chart')",
            name=op.f("ck_writing_visual_assets_visual_asset_stimulus_valid"),
        ),
    )
    op.create_index("ix_writing_visual_assets_user_id", "writing_visual_assets", ["user_id"], unique=False)

    op.create_table(
        "speaking_audio_artifacts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("part", sa.Text(), nullable=False),
        sa.Column("question_id", sa.Text(), nullable=True),
        sa.Column("question_version", sa.Text(), nullable=False, server_default="v1"),
        sa.Column("source_recording", sa.Text(), nullable=False, server_default="file_upload"),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("codec_hint", sa.Text(), nullable=True),
        sa.Column("byte_length", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("duration_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sample_rate_hz", sa.Integer(), nullable=True),
        sa.Column("channels", sa.Integer(), nullable=True),
        sa.Column("pa_short_audio_eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("pa_mode_supported", sa.Text(), nullable=False, server_default="ineligible"),
        sa.Column("pa_ineligible_reason", sa.Text(), nullable=True),
        sa.Column("retention_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_speaking_audio_artifacts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_speaking_audio_artifacts")),
        sa.UniqueConstraint("object_key", name=op.f("uq_speaking_audio_artifacts_object_key")),
        sa.CheckConstraint(
            "part IN ('part1', 'part2', 'part3')",
            name=op.f("ck_speaking_audio_artifacts_audio_artifact_part_valid"),
        ),
        sa.CheckConstraint(
            "source_recording IN ('microphone_live', 'file_upload', 'synthetic_fixture')",
            name=op.f("ck_speaking_audio_artifacts_audio_artifact_source_valid"),
        ),
        sa.CheckConstraint(
            "media_type IN ('audio/wav', 'audio/ogg', 'audio/webm', 'audio/flac', 'audio/mpeg')",
            name=op.f("ck_speaking_audio_artifacts_audio_artifact_media_valid"),
        ),
        sa.CheckConstraint(
            "byte_length >= 1 AND byte_length <= 52428800",
            name=op.f("ck_speaking_audio_artifacts_audio_artifact_bytes_valid"),
        ),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 1",
            name=op.f("ck_speaking_audio_artifacts_audio_artifact_duration_pos"),
        ),
        sa.CheckConstraint(
            "pa_mode_supported IN ('short_rest', 'chunked_unscripted_rest_gated', 'ineligible')",
            name=op.f("ck_speaking_audio_artifacts_audio_artifact_pa_mode_valid"),
        ),
    )
    op.create_index("ix_speaking_audio_artifacts_user_id", "speaking_audio_artifacts", ["user_id"], unique=False)

    op.create_table(
        "writing_composites",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=True),
        sa.Column("rounding_version", sa.Text(), nullable=False, server_default="sw-rounding-v1"),
        sa.Column("weight_policy", sa.Text(), nullable=False, server_default="sw-writing-1to2-v1"),
        sa.Column("task1_assessment_id", sa.String(length=36), nullable=False),
        sa.Column("task2_assessment_id", sa.String(length=36), nullable=False),
        sa.Column("task1_band", sa.Numeric(precision=2, scale=1), nullable=False),
        sa.Column("task2_band", sa.Numeric(precision=2, scale=1), nullable=False),
        sa.Column("writing_band_estimate", sa.Numeric(precision=2, scale=1), nullable=False),
        sa.Column("quality", sa.Text(), nullable=False),
        sa.Column("limitations_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_writing_composites_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task1_assessment_id"],
            ["assessments.id"],
            name=op.f("fk_writing_composites_task1_assessment_id_assessments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task2_assessment_id"],
            ["assessments.id"],
            name=op.f("fk_writing_composites_task2_assessment_id_assessments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_writing_composites")),
        sa.UniqueConstraint(
            "user_id",
            "task1_assessment_id",
            "task2_assessment_id",
            name="uq_writing_composites_pair",
        ),
        sa.CheckConstraint(
            "module IN ('academic', 'general_training')",
            name=op.f("ck_writing_composites_writing_comp_module_valid"),
        ),
        sa.CheckConstraint(
            "quality IN ('provisional', 'calibrated')",
            name=op.f("ck_writing_composites_writing_comp_quality_valid"),
        ),
        sa.CheckConstraint(
            _band_expr("task1_band", dialect, allow_null=True),
            name=op.f("ck_writing_composites_writing_comp_t1_band_valid"),
        ),
        sa.CheckConstraint(
            _band_expr("task2_band", dialect, allow_null=True),
            name=op.f("ck_writing_composites_writing_comp_t2_band_valid"),
        ),
        sa.CheckConstraint(
            _band_expr("writing_band_estimate", dialect, allow_null=True),
            name=op.f("ck_writing_composites_writing_comp_est_band_valid"),
        ),
    )
    op.create_index("ix_writing_composites_user_id", "writing_composites", ["user_id"], unique=False)
    op.create_index(
        "ix_writing_composites_task1_assessment_id", "writing_composites", ["task1_assessment_id"], unique=False
    )
    op.create_index(
        "ix_writing_composites_task2_assessment_id", "writing_composites", ["task2_assessment_id"], unique=False
    )

    op.create_table(
        "privacy_receipts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id_sha256", sa.String(length=64), nullable=False),
        sa.Column("receipt_kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_privacy_receipts")),
        sa.CheckConstraint(
            "receipt_kind IN ('export', 'delete', 'media_delete_compensation')",
            name=op.f("ck_privacy_receipts_privacy_receipt_kind_valid"),
        ),
    )
    op.create_index("ix_privacy_receipts_user_id_sha256", "privacy_receipts", ["user_id_sha256"], unique=False)

    # 2. Extend byok_connections
    op.add_column(
        "byok_connections",
        sa.Column("f0_tier_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    # 3. Extend assessment_jobs
    op.add_column(
        "assessment_jobs",
        sa.Column("pipeline_stage", sa.Text(), nullable=False, server_default="queued"),
    )
    op.add_column(
        "assessment_jobs",
        sa.Column("asr_status", sa.Text(), nullable=False, server_default="not_applicable"),
    )
    op.add_column(
        "assessment_jobs",
        sa.Column("pa_status", sa.Text(), nullable=False, server_default="not_applicable"),
    )

    # 4. Extend assessments
    op.add_column("assessments", sa.Column("speaking_transcript_json", sa.Text(), nullable=True))
    op.add_column("assessments", sa.Column("visual_grounding_json", sa.Text(), nullable=True))
    op.add_column("assessments", sa.Column("model_runs_json", sa.Text(), nullable=True))

    # 5. Extend assessment_evidence
    if dialect == "postgresql":
        op.add_column("assessment_evidence", sa.Column("audio_artifact_id", sa.String(length=36), nullable=True))
        op.add_column("assessment_evidence", sa.Column("part", sa.Text(), nullable=True))
        op.add_column("assessment_evidence", sa.Column("evidence_source", sa.Text(), nullable=True))
        op.add_column("assessment_evidence", sa.Column("source_model_version", sa.Text(), nullable=True))
        op.create_foreign_key(
            op.f("fk_assessment_evidence_audio_artifact_id_speaking_audio_artifacts"),
            "assessment_evidence",
            "speaking_audio_artifacts",
            ["audio_artifact_id"],
            ["id"],
            ondelete="SET NULL",
        )
    else:
        with op.batch_alter_table("assessment_evidence", recreate="always") as batch_op:
            batch_op.add_column(sa.Column("audio_artifact_id", sa.String(length=36), nullable=True))
            batch_op.add_column(sa.Column("part", sa.Text(), nullable=True))
            batch_op.add_column(sa.Column("evidence_source", sa.Text(), nullable=True))
            batch_op.add_column(sa.Column("source_model_version", sa.Text(), nullable=True))
            batch_op.create_foreign_key(
                op.f("fk_assessment_evidence_audio_artifact_id_speaking_audio_artifacts"),
                "speaking_audio_artifacts",
                ["audio_artifact_id"],
                ["id"],
                ondelete="SET NULL",
            )
    op.create_index(
        "ix_assessment_evidence_audio_artifact_id",
        "assessment_evidence",
        ["audio_artifact_id"],
        unique=False,
    )

    # 6. Extend submissions (nullable/defaulted v2 columns + widen task_valid for single-part Speaking)
    sub_cols = [
        sa.Column("module", sa.Text(), nullable=True),
        sa.Column("task_subtype", sa.Text(), nullable=True),
        sa.Column("prompt_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("gt_letter_context_json", sa.Text(), nullable=True),
        sa.Column("stimulus_source", sa.Text(), nullable=True),
        sa.Column("approved_stimulus_id", sa.Text(), nullable=True),
        sa.Column("visual_asset_id", sa.String(length=36), nullable=True),
        sa.Column("structured_visual_context_json", sa.Text(), nullable=True),
        sa.Column("speaking_parts_json", sa.Text(), nullable=True),
        sa.Column("consent_cloud_image", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consent_cloud_audio", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("byok_connection_id", sa.String(length=36), nullable=True),
        sa.Column("session_id", sa.Text(), nullable=True),
    ]
    if dialect == "postgresql":
        for c in sub_cols:
            op.add_column("submissions", c)
        op.drop_constraint(op.f("ck_submissions_task_valid"), "submissions", type_="check")
        op.create_check_constraint(
            op.f("ck_submissions_task_valid"),
            "submissions",
            f"task IN {NEW_TASKS}",
        )
        op.create_check_constraint(
            op.f("ck_submissions_submission_module_valid"),
            "submissions",
            "module IS NULL OR module IN ('academic', 'general_training')",
        )
        op.create_foreign_key(
            op.f("fk_submissions_visual_asset_id_writing_visual_assets"),
            "submissions",
            "writing_visual_assets",
            ["visual_asset_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_foreign_key(
            op.f("fk_submissions_byok_connection_id_byok_connections"),
            "submissions",
            "byok_connections",
            ["byok_connection_id"],
            ["id"],
            ondelete="SET NULL",
        )
    else:
        with op.batch_alter_table("submissions", recreate="always") as batch_op:
            for c in sub_cols:
                batch_op.add_column(c)
            batch_op.drop_constraint(op.f("ck_submissions_task_valid"), type_="check")
            batch_op.create_check_constraint(
                op.f("ck_submissions_task_valid"),
                f"task IN {NEW_TASKS}",
            )
            batch_op.create_check_constraint(
                op.f("ck_submissions_submission_module_valid"),
                "module IS NULL OR module IN ('academic', 'general_training')",
            )
            batch_op.create_foreign_key(
                op.f("fk_submissions_visual_asset_id_writing_visual_assets"),
                "writing_visual_assets",
                ["visual_asset_id"],
                ["id"],
                ondelete="SET NULL",
            )
            batch_op.create_foreign_key(
                op.f("fk_submissions_byok_connection_id_byok_connections"),
                "byok_connections",
                ["byok_connection_id"],
                ["id"],
                ondelete="SET NULL",
            )
    op.create_index("ix_submissions_visual_asset_id", "submissions", ["visual_asset_id"], unique=False)
    op.create_index("ix_submissions_byok_connection_id", "submissions", ["byok_connection_id"], unique=False)


_POLICY_DOC = "docs/lanes/be/MIGRATION-ROLLBACK-POLICY.md"

_V2_DOWNGRADE_PREFLIGHT_CHECKS: tuple[tuple[str, str], ...] = (
    ("user_preferences", "SELECT COUNT(*) FROM user_preferences"),
    ("writing_visual_assets", "SELECT COUNT(*) FROM writing_visual_assets"),
    ("speaking_audio_artifacts", "SELECT COUNT(*) FROM speaking_audio_artifacts"),
    ("writing_composites", "SELECT COUNT(*) FROM writing_composites"),
    ("privacy_receipts", "SELECT COUNT(*) FROM privacy_receipts"),
    (
        "submissions.v2_speaking_tasks",
        "SELECT COUNT(*) FROM submissions WHERE task IN ('part1', 'part2', 'part3')",
    ),
    (
        "submissions.v2_columns",
        "SELECT COUNT(*) FROM submissions "
        "WHERE module IS NOT NULL "
        "OR task_subtype IS NOT NULL "
        "OR prompt_id IS NOT NULL "
        "OR prompt_version IS NOT NULL "
        "OR gt_letter_context_json IS NOT NULL "
        "OR stimulus_source IS NOT NULL "
        "OR approved_stimulus_id IS NOT NULL "
        "OR visual_asset_id IS NOT NULL "
        "OR structured_visual_context_json IS NOT NULL "
        "OR speaking_parts_json IS NOT NULL "
        "OR consent_cloud_image = TRUE "
        "OR consent_cloud_audio = TRUE "
        "OR byok_connection_id IS NOT NULL "
        "OR session_id IS NOT NULL",
    ),
    (
        "assessments.v2_columns",
        "SELECT COUNT(*) FROM assessments "
        "WHERE speaking_transcript_json IS NOT NULL "
        "OR visual_grounding_json IS NOT NULL "
        "OR model_runs_json IS NOT NULL",
    ),
    (
        "assessment_evidence.v2_columns",
        "SELECT COUNT(*) FROM assessment_evidence "
        "WHERE audio_artifact_id IS NOT NULL "
        "OR part IS NOT NULL "
        "OR evidence_source IS NOT NULL "
        "OR source_model_version IS NOT NULL",
    ),
    (
        "assessment_jobs.v2_columns",
        "SELECT COUNT(*) FROM assessment_jobs "
        "WHERE asr_status <> 'not_applicable' "
        "OR pa_status <> 'not_applicable' "
        "OR pipeline_stage NOT IN ('queued', 'terminal')",
    ),
    (
        "byok_connections.f0_tier_verified",
        "SELECT COUNT(*) FROM byok_connections WHERE f0_tier_verified = TRUE",
    ),
)


def _assert_0005_downgrade_compatible() -> None:
    bind = op.get_bind()
    blockers: list[str] = []
    for label, query in _V2_DOWNGRADE_PREFLIGHT_CHECKS:
        count = int(bind.execute(sa.text(query)).scalar_one())
        if count > 0:
            blockers.append(f"{label}={count}")
    if blockers:
        summary = ", ".join(blockers)
        raise RuntimeError(
            "Refusing destructive downgrade 0005_sw_api_v2_verticals -> "
            "0004_campaign12_integrity_and_speech_meters: incompatible sw-api-v2 data detected "
            f"({summary}). Zero rows or schema objects were mutated. "
            f"Restore from backup instead of downgrading populated v2 data; see {_POLICY_DOC}."
        )


def downgrade() -> None:
    if not context.is_offline_mode():
        _assert_0005_downgrade_compatible()

    dialect = op.get_bind().dialect.name

    op.drop_index("ix_submissions_byok_connection_id", table_name="submissions")
    op.drop_index("ix_submissions_visual_asset_id", table_name="submissions")

    sub_col_names = [
        "session_id",
        "byok_connection_id",
        "consent_cloud_audio",
        "consent_cloud_image",
        "speaking_parts_json",
        "structured_visual_context_json",
        "visual_asset_id",
        "approved_stimulus_id",
        "stimulus_source",
        "gt_letter_context_json",
        "prompt_version",
        "prompt_id",
        "task_subtype",
        "module",
    ]
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("fk_submissions_byok_connection_id_byok_connections"), "submissions", type_="foreignkey"
        )
        op.drop_constraint(
            op.f("fk_submissions_visual_asset_id_writing_visual_assets"), "submissions", type_="foreignkey"
        )
        op.drop_constraint(op.f("ck_submissions_submission_module_valid"), "submissions", type_="check")
        op.drop_constraint(op.f("ck_submissions_task_valid"), "submissions", type_="check")
        op.create_check_constraint(
            op.f("ck_submissions_task_valid"),
            "submissions",
            f"task IN {OLD_TASKS}",
        )
        for col in sub_col_names:
            op.drop_column("submissions", col)
    else:
        with op.batch_alter_table("submissions", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("fk_submissions_byok_connection_id_byok_connections"), type_="foreignkey"
            )
            batch_op.drop_constraint(
                op.f("fk_submissions_visual_asset_id_writing_visual_assets"), type_="foreignkey"
            )
            batch_op.drop_constraint(op.f("ck_submissions_submission_module_valid"), type_="check")
            batch_op.drop_constraint(op.f("ck_submissions_task_valid"), type_="check")
            batch_op.create_check_constraint(
                op.f("ck_submissions_task_valid"),
                f"task IN {OLD_TASKS}",
            )
            for col in sub_col_names:
                batch_op.drop_column(col)

    op.drop_index("ix_assessment_evidence_audio_artifact_id", table_name="assessment_evidence")
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("fk_assessment_evidence_audio_artifact_id_speaking_audio_artifacts"),
            "assessment_evidence",
            type_="foreignkey",
        )
        for col in ("source_model_version", "evidence_source", "part", "audio_artifact_id"):
            op.drop_column("assessment_evidence", col)
    else:
        with op.batch_alter_table("assessment_evidence", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("fk_assessment_evidence_audio_artifact_id_speaking_audio_artifacts"),
                type_="foreignkey",
            )
            for col in ("source_model_version", "evidence_source", "part", "audio_artifact_id"):
                batch_op.drop_column(col)

    if dialect == "postgresql":
        for col in ("model_runs_json", "visual_grounding_json", "speaking_transcript_json"):
            op.drop_column("assessments", col)
    else:
        with op.batch_alter_table("assessments", recreate="always") as batch_op:
            for col in ("model_runs_json", "visual_grounding_json", "speaking_transcript_json"):
                batch_op.drop_column(col)

    if dialect == "postgresql":
        for col in ("pa_status", "asr_status", "pipeline_stage"):
            op.drop_column("assessment_jobs", col)
    else:
        op.drop_index("ix_assessment_jobs_claimable", table_name="assessment_jobs")
        op.drop_index("ix_assessment_jobs_stale_leases", table_name="assessment_jobs")
        with op.batch_alter_table("assessment_jobs", recreate="always") as batch_op:
            for col in ("pa_status", "asr_status", "pipeline_stage"):
                batch_op.drop_column(col)
        op.create_index(
            "ix_assessment_jobs_claimable",
            "assessment_jobs",
            ["created_at", "next_attempt_at"],
            unique=False,
            postgresql_where=sa.text(CLAIMABLE_WHERE),
            sqlite_where=sa.text(CLAIMABLE_WHERE),
        )
        op.create_index(
            "ix_assessment_jobs_stale_leases",
            "assessment_jobs",
            ["lease_expires_at"],
            unique=False,
            postgresql_where=sa.text("state = 'processing'"),
            sqlite_where=sa.text("state = 'processing'"),
        )

    if dialect == "postgresql":
        op.drop_column("byok_connections", "f0_tier_verified")
    else:
        with op.batch_alter_table("byok_connections", recreate="always") as batch_op:
            batch_op.drop_column("f0_tier_verified")

    op.drop_index("ix_privacy_receipts_user_id_sha256", table_name="privacy_receipts")
    op.drop_table("privacy_receipts")

    op.drop_index("ix_writing_composites_task2_assessment_id", table_name="writing_composites")
    op.drop_index("ix_writing_composites_task1_assessment_id", table_name="writing_composites")
    op.drop_index("ix_writing_composites_user_id", table_name="writing_composites")
    op.drop_table("writing_composites")

    op.drop_index("ix_speaking_audio_artifacts_user_id", table_name="speaking_audio_artifacts")
    op.drop_table("speaking_audio_artifacts")

    op.drop_index("ix_writing_visual_assets_user_id", table_name="writing_visual_assets")
    op.drop_table("writing_visual_assets")

    op.drop_index("ix_user_preferences_user_id", table_name="user_preferences")
    op.drop_table("user_preferences")
