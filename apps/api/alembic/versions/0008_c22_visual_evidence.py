"""Preserve source-bound private visual facts separately from the V2 wire summary.

Revision ID: 0008_c22_visual_evidence
Revises: 0007_c22_speaking_binding
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0008_c22_visual_evidence"
down_revision: str | None = "0007_c22_speaking_binding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "assessments"
_COLUMN = "visual_source_evidence_json"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Text(), nullable=True))


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Downgrade of 0008_c22_visual_evidence requires a live database for its data check.")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("LOCK TABLE assessments IN ACCESS EXCLUSIVE MODE"))
    stored_evidence = bind.execute(sa.text(
        "SELECT 1 FROM assessments WHERE visual_source_evidence_json IS NOT NULL LIMIT 1"
    )).first()
    if stored_evidence is not None:
        raise RuntimeError(
            "Refusing destructive downgrade 0008_c22_visual_evidence -> 0007_c22_speaking_binding: "
            "verified private visual evidence exists."
        )
    op.drop_column(_TABLE, _COLUMN)
