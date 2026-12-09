"""Persist server-verified single-question Speaking upload bindings.

Revision ID: 0007_c22_speaking_binding
Revises: 0006_c22_custom_practice
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0007_c22_speaking_binding"
down_revision: str | None = "0006_c22_custom_practice"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "speaking_audio_artifacts"
_COLUMN = "single_question_binding_json"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Text(), nullable=True))


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Downgrade of 0007_c22_speaking_binding requires a live database for its data check.")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("LOCK TABLE speaking_audio_artifacts IN ACCESS EXCLUSIVE MODE"))
    has_binding = bind.execute(sa.text(
        "SELECT 1 FROM speaking_audio_artifacts WHERE single_question_binding_json IS NOT NULL LIMIT 1"
    )).first()
    if has_binding is not None:
        raise RuntimeError(
            "Refusing destructive downgrade 0007_c22_speaking_binding -> 0006_c22_custom_practice: "
            "verified single-question audio bindings exist."
        )
    op.drop_column(_TABLE, _COLUMN)
