"""Оценка стоимости вызова модели в журнале (этап 4, шаг 3).

Клиент платит за токены сам (BYOK), и единственный способ показать ему расход —
считать его по токенам ответа и открытому прайсу (`llm/pricing.py`). Это
оценка, а не счёт провайдера: у крупных клиентов цены договорные. Модели вне
таблицы цен оставляют колонку пустой — вызов при этом работает.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-17 18:35:31.460468
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "llm_call", sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("llm_call", "cost_usd")
