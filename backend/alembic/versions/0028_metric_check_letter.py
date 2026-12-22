"""Письмо «Метрике нужна проверка» (этап 9, шаг 5; S15).

Новая версия SQL метрики приходит непроверенной (15.2), продакт может
предложить метрику (раздел 16) — в обоих случаях пишем аналитикам компании.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'invite', 'password_reset', 'member_joined', "
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed', "
    "'plan_change_requested', 'plan_change_approved', 'plan_change_returned', "
    "'plan_change_overdue', 'analysis_due', 'stopped_early', 'dev_task_edited', "
    "'analysis_confirmation_needed', 'conclusion_review_needed', "
    "'conclusion_returned', 'conclusion_approved', 'test_decided'"
)
NEW_KINDS = "'metric_check_needed'"


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    _set_kinds(f"{KINDS}, {NEW_KINDS}")


def downgrade() -> None:
    op.execute(f"DELETE FROM notification WHERE kind IN ({NEW_KINDS})")
    _set_kinds(KINDS)
