"""Письма проверки дизайна и отметка о напоминании (этап 5, шаг 4; S15, 15.4).

`test.review_reminded_at` — напоминание уходит один раз на отправку. Отметка
стоит в строке теста, а не выводится из таблицы писем: письма со временем
чистят, и тест не должен от этого напомнить о себе снова.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = "'invite', 'password_reset', 'member_joined'"
REVIEW_KINDS = (
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed'"
)


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    op.add_column(
        "test", sa.Column("review_reminded_at", sa.DateTime(timezone=True), nullable=True)
    )
    _set_kinds(f"{KINDS}, {REVIEW_KINDS}")


def downgrade() -> None:
    # Прежний код этих писем не соберёт: шаблонов для них у него нет.
    op.execute(f"DELETE FROM notification WHERE kind IN ({REVIEW_KINDS})")
    _set_kinds(KINDS)
    op.drop_column("test", "review_reminded_at")
