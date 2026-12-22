"""Разбор SQL до отправки в хранилище (tech-spec 4, ТЗ D6).

Первый из двух рубежей «только чтение»: здесь запрос разбирается `sqlglot`
в диалекте подключения и отклоняется, если это не чтение или он трогает то,
чего компания Verdict не показывала. Второй рубеж — права самой базы
(`readonly=1`, транзакция только на чтение): guard можно обойти лишь вместе
с ним.

Проверяется запрос целиком, а не «начинается ли он со SELECT»: `WITH x AS
(INSERT …) SELECT * FROM x` начинается со слова WITH и пишет в базу.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from verdict.core.errors import AppError, register_messages
from verdict.modules.warehouse.models import Driver

register_messages(
    {
        "sql_parse_error": {
            "ru": "Не удалось разобрать SQL.",
            "en": "The SQL could not be parsed.",
        },
        "sql_empty": {"ru": "Пустой запрос.", "en": "Empty query."},
        "sql_multiple_statements": {
            "ru": "Разрешён один запрос, без нескольких операторов.",
            "en": "Only a single statement is allowed.",
        },
        "sql_not_select": {
            "ru": "Разрешено только чтение: SELECT или WITH … SELECT.",
            "en": "Read-only queries are allowed: SELECT or WITH … SELECT.",
        },
        "sql_writes": {
            "ru": "Запрос меняет данные или схему.",
            "en": "The query changes data or schema.",
        },
        "sql_function_not_allowed": {
            "ru": "Эта функция запрещена: через неё читают и пишут файлы и чужие базы.",
            "en": "This function is not allowed: it reads or writes files and remote databases.",
        },
        "sql_table_not_visible": {
            "ru": "Таблица не входит в видимые для Verdict.",
            "en": "This table is not among the ones visible to Verdict.",
        },
        "sql_column_excluded": {
            "ru": "Колонка исключена из видимых.",
            "en": "This column is excluded from the visible ones.",
        },
        "sql_star_with_excluded_columns": {
            "ru": "В таблице есть исключённые колонки — перечислите нужные вместо «*».",
            "en": "The table has excluded columns — list the ones you need instead of “*”.",
        },
    }
)

DIALECTS: dict[Driver, str] = {
    Driver.POSTGRES: "postgres",
    Driver.CLICKHOUSE: "clickhouse",
    Driver.BIGQUERY: "bigquery",
}

# Узлы, которые меняют данные, схему или состояние сеанса. Ищутся по всему
# дереву: вложенный INSERT опаснее верхнеуровневого, его труднее заметить.
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.TruncateTable,
    exp.Merge,
    exp.Grant,
    exp.Revoke,
    exp.Copy,
    exp.Set,
    exp.Use,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Attach,
    exp.Detach,
    exp.Analyze,
    exp.Refresh,
    exp.Cache,
    exp.Export,
    exp.LoadData,
    exp.Into,
    # Всё, что sqlglot не разобрал в конкретный узел (CALL, VACUUM, SET ROLE…).
    exp.Command,
)

# Функции, через которые читают файлы, ходят в чужие базы или вешают сервер.
# Имена сравниваются без регистра; список — общий для всех диалектов, чтобы
# запрос в «не том» диалекте не проскочил.
FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        # PostgreSQL
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_sleep",
        "pg_sleep_for",
        "lo_import",
        "lo_export",
        "dblink",
        "dblink_exec",
        "query_to_xml",
        "pg_terminate_backend",
        # ClickHouse: табличные функции — дыра и в чтение, и в запись
        "file",
        "url",
        "s3",
        "s3cluster",
        "remote",
        "remotesecure",
        "cluster",
        "clusterallreplicas",
        "mysql",
        "postgresql",
        "mongodb",
        "jdbc",
        "odbc",
        "hdfs",
        "azureblobstorage",
        "input",
        "executable",
        "sleep",
        "sleepeachrow",
        # BigQuery
        "external_query",
        "session_user",
    }
)


class SqlGuardError(AppError):
    status_code = 422


@dataclass(frozen=True, slots=True)
class TableRef:
    """Таблица в хранилище: схема и имя, сравниваются без регистра."""

    schema: str
    name: str

    @classmethod
    def of(cls, schema: str, name: str) -> TableRef:
        return cls(schema.strip().lower(), name.strip().lower())


@dataclass(frozen=True, slots=True)
class VisibleTable:
    table: TableRef
    excluded_columns: frozenset[str] = frozenset()

    @classmethod
    def of(cls, schema: str, name: str, excluded_columns: Iterable[str] = ()) -> VisibleTable:
        return cls(
            TableRef.of(schema, name),
            frozenset(column.strip().lower() for column in excluded_columns if column.strip()),
        )


@dataclass(frozen=True, slots=True)
class CheckedQuery:
    """Разобранный запрос: сам SQL и таблицы, которые он читает."""

    sql: str
    tables: tuple[TableRef, ...]


def check(
    sql: str,
    *,
    driver: Driver,
    visible: Collection[VisibleTable],
    default_schema: str = "",
) -> CheckedQuery:
    """Проверить запрос. Поднимает `SqlGuardError`, если выполнять его нельзя.

    `default_schema` — куда относить таблицы без схемы (`public` в PostgreSQL,
    база подключения в ClickHouse, датасет в BigQuery).
    """
    tree, checked = _scan(sql, driver=driver, default_schema=default_schema)
    _reject_hidden(tree, tables=checked.tables, visible=visible)
    return checked


def read_only(sql: str, *, driver: Driver, default_schema: str = "") -> CheckedQuery:
    """Разобрать запрос и убедиться, что это чтение. Видимость таблиц не трогает.

    Нужно там, где таблицы определяются разбором, а не сверяются со списком:
    пример запроса сохраняют и без привязки к видимым таблицам конкретного
    подключения — `{exposure}` выбирают только при проверке. Видимость всё
    равно проверит `check` перед выполнением.
    """
    return _scan(sql, driver=driver, default_schema=default_schema)[1]


def output_columns(sql: str, *, driver: Driver) -> list[str] | None:
    """Имена колонок ответа в нижнем регистре; `None` — если их не узнать без базы.

    Нужно договорам «запрос обязан вернуть такие колонки» (SQL метрики): `*`
    разбор не раскроет, и тогда решает хранилище. Безымянное выражение имени не
    даёт и в договор попасть не может — его просто нет в списке.
    """
    tree = _parse(sql, driver=driver)
    if not isinstance(tree, exp.Query):
        return None
    names = [name.lower() for name in tree.named_selects]
    if "*" in names:
        return None
    return [name for name in names if name]


def _scan(sql: str, *, driver: Driver, default_schema: str) -> tuple[exp.Expression, CheckedQuery]:
    tree = _parse(sql, driver=driver)
    _reject_writes(tree)
    _reject_functions(tree)
    tables = _tables(tree, default_schema=default_schema)
    return tree, CheckedQuery(sql=sql.strip().rstrip(";").strip(), tables=tables)


def _parse(sql: str, *, driver: Driver) -> exp.Expression:
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise SqlGuardError("sql_empty")

    dialect = DIALECTS[driver]
    try:
        statements = [tree for tree in sqlglot.parse(text, dialect=dialect) if tree is not None]
    except ParseError as error:
        raise SqlGuardError("sql_parse_error", {"reason": str(error)}) from error
    if not statements:
        raise SqlGuardError("sql_empty")
    if len(statements) > 1:
        raise SqlGuardError("sql_multiple_statements")

    tree = statements[0]
    if not isinstance(tree, exp.Select | exp.Union | exp.Subquery):
        raise SqlGuardError("sql_not_select")
    return tree


def _reject_writes(tree: exp.Expression) -> None:
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SqlGuardError("sql_writes", {"node": type(node).__name__.lower()})


def _reject_functions(tree: exp.Expression) -> None:
    for node in tree.find_all(exp.Func):
        # Незнакомая sqlglot функция разбирается в Anonymous, её имя — в `this`.
        name = (str(node.this) if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
        if name in FORBIDDEN_FUNCTIONS:
            raise SqlGuardError("sql_function_not_allowed", {"function": name})


def _cte_names(tree: exp.Expression) -> set[str]:
    return {cte.alias.lower() for cte in tree.find_all(exp.CTE) if cte.alias}


def _tables(tree: exp.Expression, *, default_schema: str) -> tuple[TableRef, ...]:
    ctes = _cte_names(tree)
    found: list[TableRef] = []
    for node in tree.find_all(exp.Table):
        if isinstance(node.this, exp.Anonymous):
            # Табличная функция: `FROM file(…)`, `FROM remote(…)`.
            raise SqlGuardError(
                "sql_function_not_allowed", {"function": str(node.this.this).lower()}
            )
        name = node.name
        if not name:
            raise SqlGuardError("sql_parse_error", {"reason": "таблица без имени"})
        if not node.db and name.lower() in ctes:
            continue  # имя из WITH, а не таблица хранилища
        table = TableRef.of(node.db or default_schema, name)
        if table not in found:
            found.append(table)
    return tuple(found)


def _reject_hidden(
    tree: exp.Expression, *, tables: tuple[TableRef, ...], visible: Collection[VisibleTable]
) -> None:
    allowed = {item.table: item for item in visible}
    for table in tables:
        if table not in allowed:
            raise SqlGuardError(
                "sql_table_not_visible", {"table": f"{table.schema}.{table.name}".strip(".")}
            )

    excluded = {column for table in tables for column in allowed[table].excluded_columns}
    if not excluded:
        return
    # `SELECT *` по таблице с исключёнными колонками вернул бы и их.
    # `count(*)` звёздочкой не считается: наружу уходит число, а не колонки.
    if any(_is_projection_star(node) for node in tree.find_all(exp.Star)):
        raise SqlGuardError("sql_star_with_excluded_columns")
    for node in tree.find_all(exp.Column):
        if node.name.lower() in excluded:
            raise SqlGuardError("sql_column_excluded", {"column": node.name.lower()})


def _is_projection_star(node: exp.Star) -> bool:
    """`SELECT *` и `SELECT t.*` — да; `count(*)` — нет."""
    parent = node.parent
    if isinstance(parent, exp.Func):
        return False
    return isinstance(parent, exp.Select | exp.Column | exp.Subquery | exp.Union)
