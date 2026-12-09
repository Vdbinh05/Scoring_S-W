"""Campaign 22 custom practice schema: user_questions table and additive custom-practice columns.

Revision ID: 0006_c22_custom_practice
Revises: 0005_sw_api_v2_verticals
Create Date: 2026-12-09 09:40:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0006_c22_custom_practice"
down_revision: str | None = "0005_sw_api_v2_verticals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY_DOC = "docs/lanes/be/MIGRATION-ROLLBACK-POLICY.md"

_C22_DOWNGRADE_PREFLIGHT_CHECKS: tuple[tuple[str, str], ...] = (
    ("user_questions", "SELECT COUNT(*) FROM user_questions"),
    (
        "submissions.c22_columns",
        "SELECT COUNT(*) FROM submissions "
        "WHERE assessment_scope IS NOT NULL "
        "OR question_source IS NOT NULL "
        "OR custom_question_id IS NOT NULL "
        "OR question_item_id IS NOT NULL "
        "OR prompt_snapshot_json IS NOT NULL",
    ),
    (
        "speaking_audio_artifacts.c22_columns",
        "SELECT COUNT(*) FROM speaking_audio_artifacts "
        "WHERE custom_question_id IS NOT NULL "
        "OR question_item_id IS NOT NULL "
        "OR question_text_sha256 IS NOT NULL",
    ),
)


def upgrade() -> None:
    dialect = op.get_bind().dialect.name

    # 1. Owner-scoped personal question bank (`user_questions`)
    op.create_table(
        "user_questions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("skill", sa.Text(), nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("module", sa.Text(), nullable=True),
        sa.Column("task_subtype", sa.Text(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("gt_letter_context_json", sa.Text(), nullable=True),
        sa.Column("stimulus_source", sa.Text(), nullable=True),
        sa.Column("approved_stimulus_id", sa.Text(), nullable=True),
        sa.Column("visual_asset_id", sa.String(length=36), nullable=True),
        sa.Column("structured_visual_context_json", sa.Text(), nullable=True),
        sa.Column("speaking_context_json", sa.Text(), nullable=True),
        sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("provenance", sa.Text(), nullable=False, server_default="user_custom"),
        sa.Column("version_num", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_questions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["visual_asset_id"],
            ["writing_visual_assets.id"],
            name=op.f("fk_user_questions_visual_asset_id_writing_visual_assets"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_questions")),
        sa.CheckConstraint(
            "title IS NULL OR (length(title) >= 1 AND length(title) <= 200)",
            name=op.f("ck_user_questions_uq_title_len"),
        ),
        sa.CheckConstraint(
            "skill IN ('writing', 'speaking')",
            name=op.f("ck_user_questions_uq_skill_valid"),
        ),
        sa.CheckConstraint(
            "task IN ('task1', 'task2', 'part1', 'part2', 'part3', 'speaking_full')",
            name=op.f("ck_user_questions_uq_task_valid"),
        ),
        sa.CheckConstraint(
            "module IS NULL OR module IN ('academic', 'general_training')",
            name=op.f("ck_user_questions_uq_module_valid"),
        ),
        sa.CheckConstraint(
            "length(prompt) >= 1 AND length(prompt) <= 4000",
            name=op.f("ck_user_questions_uq_prompt_len"),
        ),
        sa.CheckConstraint(
            "stimulus_source IS NULL OR stimulus_source IN ('none', 'approved_dataset', 'private_upload', 'structured_inline')",
            name=op.f("ck_user_questions_uq_stimulus_source_valid"),
        ),
        sa.CheckConstraint(
            "version_num >= 1",
            name=op.f("ck_user_questions_uq_version_num_pos"),
        ),
    )
    op.create_index("ix_user_questions_user_id", "user_questions", ["user_id"], unique=False)
    op.create_index(
        "ix_user_questions_user_skill_task_archived",
        "user_questions",
        ["user_id", "skill", "task", "is_archived"],
        unique=False,
    )
    op.create_index("ix_user_questions_visual_asset_id", "user_questions", ["visual_asset_id"], unique=False)

    # 2. Additive nullable columns on `submissions`
    sub_cols = [
        sa.Column("assessment_scope", sa.Text(), nullable=True),
        sa.Column("question_source", sa.Text(), nullable=True),
        sa.Column("custom_question_id", sa.String(length=36), nullable=True),
        sa.Column("question_item_id", sa.String(length=64), nullable=True),
        sa.Column("prompt_snapshot_json", sa.Text(), nullable=True),
    ]
    if dialect == "postgresql":
        for c in sub_cols:
            op.add_column("submissions", c)
        op.create_check_constraint(
            op.f("ck_submissions_submission_assessment_scope_valid"),
            "submissions",
            "assessment_scope IS NULL OR assessment_scope IN ('single_question', 'single_part', 'full_task', 'full_speaking')",
        )
        op.create_check_constraint(
            op.f("ck_submissions_submission_question_source_valid"),
            "submissions",
            "question_source IS NULL OR question_source IN ('catalog', 'custom_saved', 'custom_inline')",
        )
        op.create_foreign_key(
            op.f("fk_submissions_custom_question_id_user_questions"),
            "submissions",
            "user_questions",
            ["custom_question_id"],
            ["id"],
            ondelete="SET NULL",
        )
    else:
        with op.batch_alter_table("submissions", recreate="always") as batch_op:
            for c in sub_cols:
                batch_op.add_column(c)
            batch_op.create_check_constraint(
                op.f("ck_submissions_submission_assessment_scope_valid"),
                "assessment_scope IS NULL OR assessment_scope IN ('single_question', 'single_part', 'full_task', 'full_speaking')",
            )
            batch_op.create_check_constraint(
                op.f("ck_submissions_submission_question_source_valid"),
                "question_source IS NULL OR question_source IN ('catalog', 'custom_saved', 'custom_inline')",
            )
            batch_op.create_foreign_key(
                op.f("fk_submissions_custom_question_id_user_questions"),
                "user_questions",
                ["custom_question_id"],
                ["id"],
                ondelete="SET NULL",
            )
    op.create_index("ix_submissions_custom_question_id", "submissions", ["custom_question_id"], unique=False)

    # 3. Additive nullable columns on `speaking_audio_artifacts`
    aud_cols = [
        sa.Column("custom_question_id", sa.String(length=36), nullable=True),
        sa.Column("question_item_id", sa.String(length=64), nullable=True),
        sa.Column("question_text_sha256", sa.String(length=64), nullable=True),
    ]
    if dialect == "postgresql":
        for c in aud_cols:
            op.add_column("speaking_audio_artifacts", c)
        op.create_foreign_key(
            op.f("fk_speaking_audio_artifacts_custom_question_id_user_questions"),
            "speaking_audio_artifacts",
            "user_questions",
            ["custom_question_id"],
            ["id"],
            ondelete="SET NULL",
        )
    else:
        with op.batch_alter_table("speaking_audio_artifacts", recreate="always") as batch_op:
            for c in aud_cols:
                batch_op.add_column(c)
            batch_op.create_foreign_key(
                op.f("fk_speaking_audio_artifacts_custom_question_id_user_questions"),
                "user_questions",
                ["custom_question_id"],
                ["id"],
                ondelete="SET NULL",
            )
    op.create_index(
        "ix_speaking_audio_artifacts_custom_question_id",
        "speaking_audio_artifacts",
        ["custom_question_id"],
        unique=False,
    )


def _assert_0006_downgrade_compatible() -> None:
    bind = op.get_bind()
    blockers: list[str] = []
    for label, query in _C22_DOWNGRADE_PREFLIGHT_CHECKS:
        count = int(bind.execute(sa.text(query)).scalar_one())
        if count > 0:
            blockers.append(f"{label}={count}")
    if blockers:
        summary = ", ".join(blockers)
        raise RuntimeError(
            "Refusing destructive downgrade 0006_c22_custom_practice -> "
            "0005_sw_api_v2_verticals: incompatible Campaign 22 custom-practice data detected "
            f"({summary}). Zero rows or schema objects were mutated. "
            f"Restore from backup instead of downgrading populated C22 data; see {_POLICY_DOC}."
        )


def downgrade() -> None:
    if not context.is_offline_mode():
        _assert_0006_downgrade_compatible()

    dialect = op.get_bind().dialect.name

    # 1. Revert `speaking_audio_artifacts`
    op.drop_index("ix_speaking_audio_artifacts_custom_question_id", table_name="speaking_audio_artifacts")
    aud_col_names = ("question_text_sha256", "question_item_id", "custom_question_id")
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("fk_speaking_audio_artifacts_custom_question_id_user_questions"),
            "speaking_audio_artifacts",
            type_="foreignkey",
        )
        for col in aud_col_names:
            op.drop_column("speaking_audio_artifacts", col)
    else:
        with op.batch_alter_table("speaking_audio_artifacts", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("fk_speaking_audio_artifacts_custom_question_id_user_questions"),
                type_="foreignkey",
            )
            for col in aud_col_names:
                batch_op.drop_column(col)

    # 2. Revert `submissions`
    op.drop_index("ix_submissions_custom_question_id", table_name="submissions")
    sub_col_names = (
        "prompt_snapshot_json",
        "question_item_id",
        "custom_question_id",
        "question_source",
        "assessment_scope",
    )
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("fk_submissions_custom_question_id_user_questions"),
            "submissions",
            type_="foreignkey",
        )
        op.drop_constraint(
            op.f("ck_submissions_submission_question_source_valid"),
            "submissions",
            type_="check",
        )
        op.drop_constraint(
            op.f("ck_submissions_submission_assessment_scope_valid"),
            "submissions",
            type_="check",
        )
        for col in sub_col_names:
            op.drop_column("submissions", col)
    else:
        with op.batch_alter_table("submissions", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("fk_submissions_custom_question_id_user_questions"),
                type_="foreignkey",
            )
            batch_op.drop_constraint(
                op.f("ck_submissions_submission_question_source_valid"),
                type_="check",
            )
            batch_op.drop_constraint(
                op.f("ck_submissions_submission_assessment_scope_valid"),
                type_="check",
            )
            for col in sub_col_names:
                batch_op.drop_column(col)

    # 3. Drop `user_questions`
    op.drop_index("ix_user_questions_visual_asset_id", table_name="user_questions")
    op.drop_index("ix_user_questions_user_skill_task_archived", table_name="user_questions")
    op.drop_index("ix_user_questions_user_id", table_name="user_questions")
    op.drop_table("user_questions")
