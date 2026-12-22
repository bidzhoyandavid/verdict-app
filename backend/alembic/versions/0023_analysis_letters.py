"""Письма анализа: «нужно подтверждение отклонений» и «нужна проверка вывода»
(этап 7, шаг 6; правило 15.5, S11, S15).

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'invite', 'password_reset', 'member_joined', "
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed', "
    "'plan_change_requested', 'plan_change_approved', 'plan_change_returned', "
    "'plan_change_overdue', 'analysis_due', 'stopped_early', 'dev_task_edited'"
)
NEW_KINDS = "'analysis_confirmation_needed', 'conclusion_review_needed'"


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    _set_kinds(f"{KINDS}, {NEW_KINDS}")


def downgrade() -> None:
    # Прежний код этих писем не соберёт: шаблонов для них у него нет.
    op.execute(f"DELETE FROM notification WHERE kind IN ({NEW_KINDS})")
    _set_kinds(KINDS)
