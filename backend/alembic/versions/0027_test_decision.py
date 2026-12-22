"""Решение команды (этап 8, шаг 5; S14, V8, правило 15.3).

`test_decision` — решения с обоснованием и анализом, по которому решали.
«Продлить» ссылается на просьбу изменить план; одобрят её — тест снова идёт
(стрелка «Вывод готов → Идёт», ADR-0008). Письмо «решение принято».

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'invite', 'password_reset', 'member_joined', "
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed', "
    "'plan_change_requested', 'plan_change_approved', 'plan_change_returned', "
    "'plan_change_overdue', 'analysis_due', 'stopped_early', 'dev_task_edited', "
    "'analysis_confirmation_needed', 'conclusion_review_needed', "
    "'conclusion_returned', 'conclusion_approved'"
)
NEW_KINDS = "'test_decided'"


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    op.create_table(
        "test_decision",
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=False),
        sa.Column("analysis_run_id", sa.Uuid(), nullable=False),
        sa.Column("plan_change_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('ship', 'no_ship', 'extend')", name=op.f("ck_test_decision_kind")
        ),
        sa.CheckConstraint("reason <> ''", name=op.f("ck_test_decision_has_reason")),
        sa.CheckConstraint(
            "(kind = 'extend') = (plan_change_id IS NOT NULL)",
            name=op.f("ck_test_decision_extend_has_change"),
        ),
        sa.ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_test_decision_test"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_decision_decided_by",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "test_id", "company_id"],
            ["analysis_run.id", "analysis_run.test_id", "analysis_run.company_id"],
            name="fk_test_decision_analysis_run",
        ),
        sa.ForeignKeyConstraint(
            ["plan_change_id"], ["plan_change.id"], name="fk_test_decision_plan_change"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_test_decision")),
    )
    op.create_index("ix_test_decision_test_created", "test_decision", ["test_id", "created_at"])
    _set_kinds(f"{KINDS}, {NEW_KINDS}")


def downgrade() -> None:
    op.execute(f"DELETE FROM notification WHERE kind IN ({NEW_KINDS})")
    _set_kinds(KINDS)
    op.drop_index("ix_test_decision_test_created", table_name="test_decision")
    op.drop_table("test_decision")
