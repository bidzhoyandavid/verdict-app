"""Схема очереди procrastinate 3.12.0.

SQL лежит копией в alembic/sql, а не читается из установленного пакета:
иначе обновление procrastinate молча меняло бы уже применённую миграцию.
Следующая версия procrastinate — новая миграция с его файлами из
procrastinate/sql/migrations.

Revision ID: 0001
Revises:
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA_SQL = Path(__file__).resolve().parents[1] / "sql" / "procrastinate_3.12.0.sql"

# Порядок важен только для читаемости: CASCADE снимает триггеры и зависимости.
DROP_SQL = r"""
DROP TABLE IF EXISTS procrastinate_events, procrastinate_periodic_defers,
    procrastinate_jobs, procrastinate_workers CASCADE;
DO $$
DECLARE fn regprocedure;
BEGIN
    FOR fn IN
        SELECT p.oid::regprocedure FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = current_schema() AND p.proname LIKE 'procrastinate\_%'
    LOOP
        EXECUTE format('DROP FUNCTION %s CASCADE', fn);
    END LOOP;
END $$;
DROP TYPE IF EXISTS procrastinate_job_to_defer_v2, procrastinate_lock_mode,
    procrastinate_job_event_type, procrastinate_job_status CASCADE;
"""


def _execute_raw(sql: str) -> None:
    # Мимо text() SQLAlchemy: в теле функций есть '%' и ':', которые он принял
    # бы за параметры. psycopg без параметров отправляет SQL как есть.
    op.get_bind().connection.driver_connection.execute(sql)  # type: ignore[union-attr]


def upgrade() -> None:
    _execute_raw(SCHEMA_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    _execute_raw(DROP_SQL)
