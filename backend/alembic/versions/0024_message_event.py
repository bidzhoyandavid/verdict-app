"""Событие в переписке: что нашёл конвейер анализа, для агента (этап 8, шаг 1).

Реплика «от системы», а не от человека: автора у неё нет, на экране её нет,
модель видит её как повод заговорить.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_roles(roles: str) -> None:
    op.drop_constraint(op.f("ck_message_role"), "message", type_="check")
    op.create_check_constraint(op.f("ck_message_role"), "message", f"role IN ({roles})")


def upgrade() -> None:
    _set_roles("'user', 'assistant', 'tool', 'event'")


def downgrade() -> None:
    # Прежний код события не знает: для него это была бы чужая роль.
    op.execute("DELETE FROM message WHERE role = 'event'")
    _set_roles("'user', 'assistant', 'tool'")
