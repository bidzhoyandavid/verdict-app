"""Одобрение и возврат вывода (этап 8, шаг 4; S12, S15).

Подпись под выводом — та же `approval`, вид `conclusion`, но со ссылкой на
прогон: аналитик одобряет конкретные числа, а не версию плана вообще.
Ссылка составная, с тестом и компанией. Письма «вывод возвращён» и «вывод
одобрен» — автору.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'invite', 'password_reset', 'member_joined', "
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed', "
    "'plan_change_requested', 'plan_change_approved', 'plan_change_returned', "
    "'plan_change_overdue', 'analysis_due', 'stopped_early', 'dev_task_edited', "
    "'analysis_confirmation_needed', 'conclusion_review_needed'"
)
NEW_KINDS = "'conclusion_returned', 'conclusion_approved'"


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    op.add_column("approval", sa.Column("analysis_run_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_approval_analysis_run",
        "approval",
        "analysis_run",
        ["analysis_run_id", "test_id", "company_id"],
        ["id", "test_id", "company_id"],
    )
    op.create_check_constraint(
        op.f("ck_approval_conclusion_has_run"),
        "approval",
        "(kind = 'conclusion') = (analysis_run_id IS NOT NULL)",
    )
    _set_kinds(f"{KINDS}, {NEW_KINDS}")


def downgrade() -> None:
    op.execute(f"DELETE FROM notification WHERE kind IN ({NEW_KINDS})")
    _set_kinds(KINDS)
    op.drop_constraint(op.f("ck_approval_conclusion_has_run"), "approval", type_="check")
    op.drop_constraint("fk_approval_analysis_run", "approval", type_="foreignkey")
    op.drop_column("approval", "analysis_run_id")
