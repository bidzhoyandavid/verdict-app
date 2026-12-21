"""Письма о запуске, изменении плана и остановке (этап 6, шаг 3; S15).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'invite', 'password_reset', 'member_joined', "
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed'"
)
RUN_KINDS = (
    "'plan_change_requested', 'plan_change_approved', 'plan_change_returned', "
    "'plan_change_overdue', 'analysis_due', 'stopped_early'"
)


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    _set_kinds(f"{KINDS}, {RUN_KINDS}")


def downgrade() -> None:
    # Прежний код этих писем не соберёт: шаблонов для них у него нет.
    op.execute(f"DELETE FROM notification WHERE kind IN ({RUN_KINDS})")
    _set_kinds(KINDS)
