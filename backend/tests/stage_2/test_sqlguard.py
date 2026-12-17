"""Контрольный набор запрещённого SQL (ТЗ 17.4, D6).

Главное требование этапа: запрос на запись отклоняется до отправки в базу.
"""

from __future__ import annotations

import pytest

from verdict.modules.warehouse.models import Driver
from verdict.modules.warehouse.sqlguard import (
    CheckedQuery,
    SqlGuardError,
    VisibleTable,
    check,
)

pytestmark = pytest.mark.stage_2

VISIBLE = [
    VisibleTable.of("public", "events", ["email", "phone"]),
    VisibleTable.of("public", "orders"),
    VisibleTable.of("public", "users"),
]
OPEN = [VisibleTable.of("public", "events"), VisibleTable.of("public", "orders")]


def guard(
    sql: str, *, driver: Driver = Driver.POSTGRES, visible: list[VisibleTable] | None = None
) -> CheckedQuery:
    return check(
        sql,
        driver=driver,
        visible=OPEN if visible is None else visible,
        default_schema="public",
    )


def code(
    sql: str, *, driver: Driver = Driver.POSTGRES, visible: list[VisibleTable] | None = None
) -> str:
    with pytest.raises(SqlGuardError) as error:
        guard(sql, driver=driver, visible=visible)
    return error.value.code


# --- чтение проходит ---------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) FROM public.events",
        "select COUNT(*) from events",
        "SELECT * FROM public.orders WHERE created_at > now() - interval '7 days'",
        "WITH recent AS (SELECT * FROM public.orders) SELECT count(*) FROM recent",
        "SELECT count(*) FROM public.events UNION ALL SELECT count(*) FROM public.orders",
        "SELECT e.id FROM public.events e JOIN public.orders o ON o.id = e.order_id",
        "SELECT count(*) FROM public.events;",
    ],
)
def test_reading_is_allowed(sql: str) -> None:
    assert guard(sql).sql


def test_tables_are_collected_with_default_schema() -> None:
    checked = guard("SELECT count(*) FROM events JOIN public.orders USING (id)")
    assert [(table.schema, table.name) for table in checked.tables] == [
        ("public", "events"),
        ("public", "orders"),
    ]


def test_cte_name_is_not_a_table() -> None:
    checked = guard("WITH recent AS (SELECT * FROM public.orders) SELECT * FROM recent")
    assert [table.name for table in checked.tables] == ["orders"]


# --- запись отклоняется ------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO public.events (id) VALUES (1)",
        "UPDATE public.events SET email = 'x'",
        "DELETE FROM public.events",
        "DROP TABLE public.events",
        "CREATE TABLE public.tmp (id int)",
        "CREATE VIEW v AS SELECT * FROM public.events",
        "ALTER TABLE public.events ADD COLUMN x int",
        "TRUNCATE TABLE public.events",
        "GRANT SELECT ON public.events TO verdict",
        "COPY public.events TO '/tmp/events.csv'",
        "SET statement_timeout = 0",
        "CALL do_something()",
        "VACUUM FULL",
        "MERGE INTO public.events USING public.orders ON TRUE WHEN MATCHED THEN DELETE",
        "SELECT * INTO public.copy_of_events FROM public.events",
        # Пишет, но начинается со слова WITH.
        "WITH x AS (INSERT INTO public.events (id) VALUES (1) RETURNING id) SELECT * FROM x",
    ],
)
def test_writing_is_refused(sql: str) -> None:
    assert code(sql) in {"sql_writes", "sql_not_select"}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; SELECT 2",
        "SELECT count(*) FROM public.events; DROP TABLE public.events",
        "SELECT 1; INSERT INTO public.events (id) VALUES (1)",
    ],
)
def test_several_statements_are_refused(sql: str) -> None:
    assert code(sql) == "sql_multiple_statements"


@pytest.mark.parametrize(
    ("sql", "driver"),
    [
        ("SELECT pg_read_file('/etc/passwd')", Driver.POSTGRES),
        ("SELECT pg_sleep(100)", Driver.POSTGRES),
        ("SELECT dblink('host=evil', 'SELECT 1')", Driver.POSTGRES),
        ("SELECT lo_export(1, '/tmp/x')", Driver.POSTGRES),
        ("SELECT * FROM file('/etc/passwd')", Driver.CLICKHOUSE),
        ("SELECT * FROM url('http://evil/x', CSV)", Driver.CLICKHOUSE),
        ("SELECT * FROM remote('evil:9000', 'db.t')", Driver.CLICKHOUSE),
        ("SELECT * FROM s3('https://bucket/x', 'CSV')", Driver.CLICKHOUSE),
        ("SELECT sleep(10)", Driver.CLICKHOUSE),
    ],
)
def test_dangerous_functions_are_refused(sql: str, driver: Driver) -> None:
    assert code(sql, driver=driver) == "sql_function_not_allowed"


def test_empty_query_is_refused() -> None:
    assert code("   ") == "sql_empty"
    assert code(";") == "sql_empty"


def test_broken_sql_is_refused() -> None:
    assert code("SELECT FROM WHERE )(") == "sql_parse_error"


def test_comment_does_not_hide_a_second_statement() -> None:
    # Комментарий съедает точку с запятой — запрос остаётся одним и читающим.
    assert guard("SELECT count(*) FROM public.events -- ; DROP TABLE public.events").sql


# --- видимость таблиц и колонок ----------------------------------------------------


def test_invisible_table_is_refused() -> None:
    assert code("SELECT * FROM public.salaries") == "sql_table_not_visible"
    assert code("SELECT * FROM secret.events") == "sql_table_not_visible"


def test_invisible_table_in_subquery_is_refused() -> None:
    sql = "SELECT count(*) FROM public.events WHERE id IN (SELECT id FROM public.salaries)"
    assert code(sql) == "sql_table_not_visible"


def test_excluded_column_is_refused() -> None:
    assert code("SELECT email FROM public.events", visible=VISIBLE) == "sql_column_excluded"
    assert (
        code("SELECT count(*) FROM public.events WHERE phone = '1'", visible=VISIBLE)
        == "sql_column_excluded"
    )


def test_star_is_refused_when_columns_are_excluded() -> None:
    assert code("SELECT * FROM public.events", visible=VISIBLE) == "sql_star_with_excluded_columns"
    # Без исключённых колонок звёздочка разрешена.
    assert guard("SELECT * FROM public.orders", visible=VISIBLE).sql


def test_count_star_is_not_a_projection_star() -> None:
    # Агрегат не возвращает колонок, поэтому исключённые ему не мешают.
    assert guard("SELECT count(*) FROM public.events", visible=VISIBLE).sql


def test_allowed_columns_pass() -> None:
    assert guard("SELECT id, created_at FROM public.events", visible=VISIBLE).sql


def test_dialect_is_taken_from_the_driver() -> None:
    # ClickHouse-специфичный синтаксис разбирается в своём диалекте.
    sql = "SELECT uniqExact(id) FROM public.events"
    assert guard(sql, driver=Driver.CLICKHOUSE).sql
