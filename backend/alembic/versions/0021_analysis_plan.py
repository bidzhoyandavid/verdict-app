"""План сравнений в версии плана и проверка назначений (этап 7, шаг 3).

- `test_plan_version.analysis`: метод и поправки, выбранные кодом. Замороженная
  версия бережёт и их: аналитик одобряет тест вместе с тем, как его посчитают.
- Источник запроса `assignment_check`: проверку назначений в журнале видно
  отдельно от базовых значений и запросов ассистента.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCES = "'connection_check', 'metric_check', 'assistant', 'analysis', 'baseline'"

FROZEN_FUNCTION = """
CREATE OR REPLACE FUNCTION test_plan_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.frozen_at IS NOT NULL
        AND (NEW.plan IS DISTINCT FROM OLD.plan
            OR NEW.estimate IS DISTINCT FROM OLD.estimate
            OR NEW.answers IS DISTINCT FROM OLD.answers
            OR NEW.number IS DISTINCT FROM OLD.number
            OR NEW.baseline_run_id IS DISTINCT FROM OLD.baseline_run_id
            {extra}OR NEW.metric_version_id IS DISTINCT FROM OLD.metric_version_id)
    THEN
        RAISE EXCEPTION 'frozen test plan version is read-only: create a new version';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
ANALYSIS = "OR NEW.analysis IS DISTINCT FROM OLD.analysis\n            "


def upgrade() -> None:
    op.add_column(
        "test_plan_version",
        sa.Column("analysis", JSONB(), server_default="{}", nullable=False),
    )
    op.execute(FROZEN_FUNCTION.replace("{extra}", ANALYSIS))
    op.drop_constraint(op.f("ck_query_run_source"), "query_run", type_="check")
    op.create_check_constraint(
        op.f("ck_query_run_source"), "query_run", f"source IN ({SOURCES}, 'assignment_check')"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_query_run_source"), "query_run", type_="check")
    # Запись о запросе терять нельзя: журнал отвечает за всё, что выполнялось.
    op.execute("UPDATE query_run SET source = 'analysis' WHERE source = 'assignment_check'")
    op.create_check_constraint(op.f("ck_query_run_source"), "query_run", f"source IN ({SOURCES})")
    op.execute(FROZEN_FUNCTION.replace("{extra}", ""))
    op.drop_column("test_plan_version", "analysis")
