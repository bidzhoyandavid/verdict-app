"""Запрос базовых значений в тесте (этап 5, шаг 3).

- Источник `baseline`: запрос аналитика на проверке дизайна (R4) в журнале
  отличим от проверки каталога и от запросов ассистента.
- `sql_template` — текст до подстановки. В `sql` параметры уже заменены
  местозаполнителями драйвера, и ни править такой запрос, ни сохранить его в
  библиотеку нельзя.
- Замороженная версия плана теперь бережёт и ссылку на запрос базовых значений:
  аналитик подписывает число вместе с тем, откуда оно взялось.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCES = "'connection_check', 'metric_check', 'assistant', 'analysis'"

FROZEN_FUNCTION = """
CREATE OR REPLACE FUNCTION test_plan_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.frozen_at IS NOT NULL
        AND (NEW.plan IS DISTINCT FROM OLD.plan
            OR NEW.estimate IS DISTINCT FROM OLD.estimate
            OR NEW.answers IS DISTINCT FROM OLD.answers
            OR NEW.number IS DISTINCT FROM OLD.number
            {extra}OR NEW.metric_version_id IS DISTINCT FROM OLD.metric_version_id)
    THEN
        RAISE EXCEPTION 'frozen test plan version is read-only: create a new version';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
BASELINE_RUN = "OR NEW.baseline_run_id IS DISTINCT FROM OLD.baseline_run_id\n            "


def upgrade() -> None:
    op.add_column(
        "query_run", sa.Column("sql_template", sa.Text(), server_default="", nullable=False)
    )
    op.drop_constraint(op.f("ck_query_run_source"), "query_run", type_="check")
    op.create_check_constraint(
        op.f("ck_query_run_source"), "query_run", f"source IN ({SOURCES}, 'baseline')"
    )
    op.execute(FROZEN_FUNCTION.replace("{extra}", BASELINE_RUN))


def downgrade() -> None:
    op.execute(FROZEN_FUNCTION.replace("{extra}", ""))
    op.drop_constraint(op.f("ck_query_run_source"), "query_run", type_="check")
    # Прежняя версия схемы источника `baseline` не знает, а запись о запросе
    # терять нельзя: журнал отвечает за всё, что выполнялось.
    op.execute("UPDATE query_run SET source = 'analysis' WHERE source = 'baseline'")
    op.create_check_constraint(op.f("ck_query_run_source"), "query_run", f"source IN ({SOURCES})")
    op.drop_column("query_run", "sql_template")
