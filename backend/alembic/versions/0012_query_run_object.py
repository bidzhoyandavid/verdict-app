"""Ссылка на объект и агрегаты ответа в журнале запросов (этап 3, шаг 3).

Раздел 14: `QueryRun` → `Test` или `Metric` / `QueryExample`, плюс
`result_shape` и `result_aggregates`. Без ссылки нельзя сказать, какую версию
метрики проверяли, а «отметить проверенным» обязано опираться на удачную
проверку именно этой версии (правило 15.2).

Строк данных здесь по-прежнему нет: структура ответа — это имена и типы
колонок, агрегаты — числа, посчитанные кодом.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "query_run",
        sa.Column("object_type", sa.String(length=40), nullable=False, server_default=""),
    )
    op.add_column("query_run", sa.Column("object_id", sa.Uuid(), nullable=True))
    op.add_column(
        "query_run",
        sa.Column(
            "result_shape",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    op.add_column(
        "query_run",
        sa.Column(
            "result_aggregates",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    # Ссылка без типа и тип без ссылки одинаково бесполезны.
    op.create_check_constraint(
        "object_both_or_none",
        "query_run",
        "(object_type = '') = (object_id IS NULL)",
    )
    # «Проверена ли версия на данных» спрашивается по объекту, а не по компании.
    op.create_index(
        "ix_query_run_object",
        "query_run",
        ["object_type", "object_id"],
        postgresql_where=sa.text("object_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_query_run_object", table_name="query_run")
    # Имя дополняет соглашение из core/db.py: ck_%(table_name)s_%(constraint_name)s.
    op.drop_constraint("object_both_or_none", "query_run", type_="check")
    op.drop_column("query_run", "result_aggregates")
    op.drop_column("query_run", "result_shape")
    op.drop_column("query_run", "object_id")
    op.drop_column("query_run", "object_type")
