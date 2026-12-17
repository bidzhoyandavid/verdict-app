"""Значения шаблона в журнале запросов (этап 3, шаг 2).

Эталонный SQL метрики пишется шаблоном (`{start}`, `{end}`, `{experiment}`,
`{exposure}`), а значения уходят в хранилище параметрами драйвера — в тексте
запроса их нет. Без этой колонки журнал отвечает «что выполняли», но не «за
какой период и по какому тесту».

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "query_run",
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )


def downgrade() -> None:
    op.drop_column("query_run", "params")
