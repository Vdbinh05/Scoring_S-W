"""Decouple pre-dispatch quota admission cap from post-dispatch actual/overage usage (`BE-007`).

Revision ID: 0003_quota_overage_decouple
Revises: 0002_b4_byok_and_quota_tables
Create Date: 2026-12-07 15:15:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_quota_overage_decouple"
down_revision: str | None = "0002_b4_byok_and_quota_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("ck_quota_ledgers_quota_within_budget"),
            "quota_ledgers",
            type_="check",
        )
        op.create_check_constraint(
            op.f("ck_quota_ledgers_quota_reserved_within_budget"),
            "quota_ledgers",
            "reserved_usage + unknown_reconcile_usage <= budget_limit",
        )
    else:
        with op.batch_alter_table("quota_ledgers", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("ck_quota_ledgers_quota_within_budget"),
                type_="check",
            )
            batch_op.create_check_constraint(
                op.f("ck_quota_ledgers_quota_reserved_within_budget"),
                "reserved_usage + unknown_reconcile_usage <= budget_limit",
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.drop_constraint(
            op.f("ck_quota_ledgers_quota_reserved_within_budget"),
            "quota_ledgers",
            type_="check",
        )
        op.create_check_constraint(
            op.f("ck_quota_ledgers_quota_within_budget"),
            "quota_ledgers",
            "app_observed_usage + reserved_usage + unknown_reconcile_usage <= budget_limit",
        )
    else:
        with op.batch_alter_table("quota_ledgers", recreate="always") as batch_op:
            batch_op.drop_constraint(
                op.f("ck_quota_ledgers_quota_reserved_within_budget"),
                type_="check",
            )
            batch_op.create_check_constraint(
                op.f("ck_quota_ledgers_quota_within_budget"),
                "app_observed_usage + reserved_usage + unknown_reconcile_usage <= budget_limit",
            )
