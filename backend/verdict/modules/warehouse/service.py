"""Публичный интерфейс модуля warehouse: подключения, видимые таблицы, лимиты.

Секрет подключения живёт только здесь: наружу уходит подключение без него,
а расшифровка (`read_secret`) делается в воркере в момент соединения.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.crypto import cipher
from verdict.core.errors import AppError, ConflictError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.warehouse import repo
from verdict.modules.warehouse.adapters import (
    Credentials,
    Probe,
    TableSchema,
    WarehouseAdapter,
    adapter_for,
)
from verdict.modules.warehouse.adapters import Limits as AdapterLimits
from verdict.modules.warehouse.adapters import WarehouseError as WarehouseAdapterError
from verdict.modules.warehouse.models import (
    CheckStatus,
    Connection,
    ConnectionCheckRun,
    ConnectionStatus,
    Driver,
    QueryLimit,
    QueryRun,
    QuerySource,
    VisibleTable,
)

register_messages(
    {
        "connection_name_taken": {
            "ru": "Подключение с таким названием уже есть.",
            "en": "A connection with this name already exists.",
        },
        "connection_not_tested": {
            "ru": "Сначала пройдите тест подключения.",
            "en": "Test the connection first.",
        },
        "connection_writable": {
            "ru": "У пользователя есть права на запись. Нужен пользователь только на чтение.",
            "en": "This user can write. A read-only user is required.",
        },
        "connection_revoked": {
            "ru": "Доступ к этому хранилищу отозван.",
            "en": "Access to this warehouse has been revoked.",
        },
        "secret_required": {
            "ru": "Укажите пароль или ключ доступа.",
            "en": "Enter a password or access key.",
        },
        "table_required": {
            "ru": "Укажите схему и таблицу.",
            "en": "Enter a schema and a table.",
        },
        "limits_out_of_range": {
            "ru": "Лимит вне допустимого диапазона. Проверьте, что все значения больше нуля, "
            "и попробуйте уменьшить таймаут или число строк.",
            "en": "The limit is out of range. Check that every value is above zero, and try a"
            " lower timeout or row count.",
        },
    }
)

# Порт по умолчанию, если его не ввели (S3: «хост/порт или URL»).
DEFAULT_PORTS: dict[Driver, int | None] = {
    Driver.POSTGRES: 5432,
    Driver.CLICKHOUSE: 8443,
    Driver.BIGQUERY: None,
}

TIMEOUT_RANGE = (1, 3600)
ROWS_RANGE = (1, 1_000_000)
# Строки анализа держит воркер в памяти: больше 20 млн единиц — уже не MVP.
ANALYSIS_ROWS_MAX = 20_000_000


@dataclass(frozen=True, slots=True)
class ConnectionDraft:
    """Что вводит человек на S3. Секрет отдельно — он сразу шифруется."""

    name: str
    driver: Driver
    host: str = ""
    port: int | None = None
    database: str = ""
    username: str = ""
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ConnectionCheck:
    """Итог «Теста подключения» — то, что показывает S3 и что сохраняется.

    Заполняют адаптеры (шаги 3–4). Здесь — только проверка, что сохранять можно:
    соединение установилось и запись запрещена самой базой.
    """

    ok: bool
    read_only: bool
    server_version: str = ""
    schemas: int = 0
    tables: int = 0
    # Подсказки о колонках с персональными данными и прочие замечания (S3).
    warnings: list[str] = field(default_factory=list)
    # Таблицы с колонками: схема, а не данные. По ней выбирают видимые таблицы
    # и из неё же собирается схема для ассистента (D5).
    catalog: list[dict[str, Any]] = field(default_factory=list)

    def as_report(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "read_only": self.read_only,
            "server_version": self.server_version,
            "schemas": self.schemas,
            "tables": self.tables,
            "warnings": list(self.warnings),
            "catalog": list(self.catalog),
        }


@dataclass(frozen=True, slots=True)
class TableChoice:
    schema_name: str
    table_name: str
    excluded_columns: tuple[str, ...] = ()


class WarehouseError(AppError):
    status_code = 422


def _check_savable(check: ConnectionCheck) -> None:
    """Сохраняем только проверенное подключение только на чтение (S3, D3)."""
    if not check.ok:
        raise WarehouseError("connection_not_tested")
    if not check.read_only:
        raise WarehouseError("connection_writable")


async def start_check(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    draft: ConnectionDraft,
    secret: str,
    settings: Settings,
    connection_id: uuid.UUID | None = None,
) -> ConnectionCheckRun:
    """Запустить «Тест подключения» (S3). Соединяется воркер, не api.

    Секрет шифруется сразу: до сохранения подключения он живёт в этой строке,
    а наружу не отдаётся ни в каком виде.
    """
    if not secret and connection_id is None:
        raise WarehouseError("secret_required")
    if connection_id is not None and not secret:
        # Правка без нового пароля: берём прежний секрет подключения.
        existing = await _active(session, company_id=company_id, connection_id=connection_id)
        secret = read_secret(existing, settings)

    check = ConnectionCheckRun(
        company_id=company_id,
        actor_id=actor_id,
        connection_id=connection_id,
        status=CheckStatus.PENDING,
        driver=draft.driver,
        host=draft.host.strip(),
        port=draft.port if draft.port is not None else DEFAULT_PORTS[draft.driver],
        database=draft.database.strip(),
        username=draft.username.strip(),
        secret_encrypted=cipher(settings).encrypt(secret),
        options=dict(draft.options),
    )
    session.add(check)
    await session.flush()
    return check


async def get_check(
    session: AsyncSession, *, company_id: uuid.UUID, check_id: uuid.UUID
) -> ConnectionCheckRun:
    check = await repo.get_check(session, company_id=company_id, check_id=check_id)
    if check is None:
        raise NotFoundError()
    return check


async def run_check(
    session: AsyncSession, *, check_id: uuid.UUID, settings: Settings
) -> ConnectionCheckRun:
    """Выполнить тест: соединиться, спросить права и прочитать каталог. Воркер."""
    check = await repo.get_check_any_company(session, check_id=check_id)
    if check is None:
        raise NotFoundError()

    credentials = Credentials(
        driver=Driver(check.driver),
        host=check.host,
        port=check.port,
        database=check.database,
        username=check.username,
        secret=cipher(settings).decrypt(check.secret_encrypted),
        options=dict(check.options),
    )
    adapter = adapter_for(credentials)
    probe = await adapter.probe()
    catalog: list[dict[str, Any]] = []
    if probe.ok:
        try:
            catalog = [
                {
                    "schema": table.schema,
                    "table": table.name,
                    "comment": table.comment,
                    "columns": [
                        {"name": column.name, "type": column.type, "comment": column.comment}
                        for column in table.columns
                    ],
                }
                for table in await adapter.catalog()
            ]
        except WarehouseAdapterError as error:
            probe = Probe(ok=False, read_only=False, error=error.code)

    check.status = CheckStatus.DONE if probe.ok else CheckStatus.FAILED
    check.report = {**check_from_probe(probe).as_report(), "error": probe.error, "catalog": catalog}
    check.finished_at = datetime.now(UTC)
    await session.flush()
    return check


def check_of(check: ConnectionCheckRun) -> ConnectionCheck:
    """Итог теста из записи — в то, что принимает сохранение подключения."""
    report = check.report
    return ConnectionCheck(
        ok=bool(report.get("ok")),
        read_only=bool(report.get("read_only")),
        server_version=str(report.get("server_version", "")),
        schemas=int(report.get("schemas", 0)),
        tables=int(report.get("tables", 0)),
        warnings=[str(message) for message in report.get("warnings", [])],
        catalog=list(report.get("catalog", [])),
    )


def draft_of(check: ConnectionCheckRun, *, name: str) -> ConnectionDraft:
    return ConnectionDraft(
        name=name,
        driver=Driver(check.driver),
        host=check.host,
        port=check.port,
        database=check.database,
        username=check.username,
        options=dict(check.options),
    )


def secret_of(check: ConnectionCheckRun, settings: Settings) -> str:
    return cipher(settings).decrypt(check.secret_encrypted)


async def create_connection(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    draft: ConnectionDraft,
    secret: str,
    check: ConnectionCheck,
    settings: Settings,
) -> Connection:
    """Новое подключение. Commit — за вызывающим."""
    name = draft.name.strip()
    if not name:
        raise WarehouseError("validation_error")
    if not secret:
        raise WarehouseError("secret_required")
    _check_savable(check)
    if await repo.name_taken(session, company_id=company_id, name=name):
        raise ConflictError("connection_name_taken")

    connection = Connection(
        company_id=company_id,
        name=name,
        driver=draft.driver,
        status=ConnectionStatus.ACTIVE,
        host=draft.host.strip(),
        port=draft.port if draft.port is not None else DEFAULT_PORTS[draft.driver],
        database=draft.database.strip(),
        username=draft.username.strip(),
        secret_encrypted=cipher(settings).encrypt(secret),
        options=dict(draft.options),
        tested_at=datetime.now(UTC),
        test_ok=True,
        test_report=check.as_report(),
        created_by=actor_id,
    )
    session.add(connection)
    await session.flush()

    audit.record(
        session,
        action="warehouse.connection.created",
        object_type="warehouse_connection",
        object_id=connection.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"name": name, "driver": draft.driver.value},
    )
    return connection


async def update_connection(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    connection_id: uuid.UUID,
    draft: ConnectionDraft,
    check: ConnectionCheck,
    settings: Settings,
    secret: str | None = None,
) -> Connection:
    """Правка подключения. `secret=None` — прежний секрет остаётся."""
    connection = await _active(session, company_id=company_id, connection_id=connection_id)
    name = draft.name.strip()
    if not name:
        raise WarehouseError("validation_error")
    _check_savable(check)
    if await repo.name_taken(session, company_id=company_id, name=name, exclude=connection_id):
        raise ConflictError("connection_name_taken")

    changed = [
        key
        for key, value in (
            ("name", name),
            ("host", draft.host.strip()),
            ("port", draft.port if draft.port is not None else DEFAULT_PORTS[draft.driver]),
            ("database", draft.database.strip()),
            ("username", draft.username.strip()),
            ("options", dict(draft.options)),
        )
        if getattr(connection, key) != value
    ]
    connection.name = name
    connection.host = draft.host.strip()
    connection.port = draft.port if draft.port is not None else DEFAULT_PORTS[draft.driver]
    connection.database = draft.database.strip()
    connection.username = draft.username.strip()
    connection.options = dict(draft.options)
    connection.tested_at = datetime.now(UTC)
    connection.test_ok = True
    connection.test_report = check.as_report()
    if secret:
        connection.secret_encrypted = cipher(settings).encrypt(secret)
        changed.append("secret")
    await session.flush()

    audit.record(
        session,
        action="warehouse.connection.updated",
        object_type="warehouse_connection",
        object_id=connection.id,
        company_id=company_id,
        actor_id=actor_id,
        # Что изменилось, а не новые значения: секрет не должен попасть в журнал.
        details={"changed": changed},
    )
    return connection


async def revoke_connection(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    connection_id: uuid.UUID,
) -> Connection:
    """Отзыв доступа (D7): секрет стирается, запросы запрещены, история остаётся."""
    connection = await _active(session, company_id=company_id, connection_id=connection_id)
    connection.status = ConnectionStatus.REVOKED
    connection.secret_encrypted = ""
    connection.revoked_at = datetime.now(UTC)
    connection.test_ok = False
    await session.flush()

    audit.record(
        session,
        action="warehouse.connection.revoked",
        object_type="warehouse_connection",
        object_id=connection.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"name": connection.name},
    )
    return connection


async def list_connections(session: AsyncSession, company_id: uuid.UUID) -> list[Connection]:
    return await repo.list_connections(session, company_id)


async def get_connection(
    session: AsyncSession, *, company_id: uuid.UUID, connection_id: uuid.UUID
) -> Connection:
    connection = await repo.get_connection(
        session, company_id=company_id, connection_id=connection_id
    )
    if connection is None:
        # 404, а не 403: по ответу нельзя узнать, что подключение существует.
        raise NotFoundError()
    return connection


async def _active(
    session: AsyncSession, *, company_id: uuid.UUID, connection_id: uuid.UUID
) -> Connection:
    connection = await get_connection(session, company_id=company_id, connection_id=connection_id)
    if connection.status == ConnectionStatus.REVOKED:
        raise ConflictError("connection_revoked")
    return connection


def credentials_for(connection: Connection, settings: Settings) -> Credentials:
    """Чем соединяться с хранилищем. Зовётся в воркере: здесь секрет расшифровывается."""
    return Credentials(
        driver=Driver(connection.driver),
        host=connection.host,
        port=connection.port,
        database=connection.database,
        username=connection.username,
        secret=read_secret(connection, settings),
        options=dict(connection.options),
    )


def adapter_for_connection(connection: Connection, settings: Settings) -> WarehouseAdapter:
    return adapter_for(credentials_for(connection, settings))


def limits_for(limits: QueryLimit, *, analysis: bool = False) -> AdapterLimits:
    """Лимиты компании в том виде, в котором их понимает адаптер.

    `analysis` — запрос анализа: строка на единицу, и потолок строк свой.
    """
    return AdapterLimits(
        timeout_seconds=limits.timeout_seconds,
        max_result_rows=limits.max_analysis_rows if analysis else limits.max_result_rows,
        max_scanned_bytes=limits.max_scanned_bytes,
    )


def check_from_probe(probe: Probe) -> ConnectionCheck:
    """Итог «Теста подключения» адаптера — в то, что сохраняет подключение."""
    return ConnectionCheck(
        ok=probe.ok,
        read_only=probe.read_only,
        server_version=probe.server_version,
        schemas=probe.schemas,
        tables=probe.tables,
        warnings=list(probe.warnings),
    )


def read_secret(connection: Connection, settings: Settings) -> str:
    """Расшифровать секрет. Вызывается только в воркере, в момент подключения."""
    if connection.status == ConnectionStatus.REVOKED or not connection.secret_encrypted:
        raise ConflictError("connection_revoked")
    return cipher(settings).decrypt(connection.secret_encrypted)


async def set_visible_tables(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    connection_id: uuid.UUID,
    tables: Sequence[TableChoice],
) -> list[VisibleTable]:
    """Список видимых таблиц приходит целиком (D4)."""
    connection = await _active(session, company_id=company_id, connection_id=connection_id)
    rows: list[VisibleTable] = []
    seen: set[tuple[str, str]] = set()
    for choice in tables:
        schema_name = choice.schema_name.strip()
        table_name = choice.table_name.strip()
        if not schema_name or not table_name:
            raise WarehouseError("table_required")
        if (schema_name, table_name) in seen:
            continue
        seen.add((schema_name, table_name))
        rows.append(
            VisibleTable(
                connection_id=connection.id,
                company_id=company_id,
                schema_name=schema_name,
                table_name=table_name,
                excluded_columns=sorted(
                    {column.strip() for column in choice.excluded_columns if column.strip()}
                ),
            )
        )

    await repo.replace_visible_tables(
        session, company_id=company_id, connection_id=connection.id, rows=rows
    )
    audit.record(
        session,
        action="warehouse.visible_tables.set",
        object_type="warehouse_connection",
        object_id=connection.id,
        company_id=company_id,
        actor_id=actor_id,
        details={
            "tables": len(rows),
            "with_excluded_columns": sum(1 for row in rows if row.excluded_columns),
        },
    )
    return rows


async def visible_tables(
    session: AsyncSession, *, company_id: uuid.UUID, connection_id: uuid.UUID
) -> list[VisibleTable]:
    # Сперва подключение: у чужого список не «пустой», а 404.
    await get_connection(session, company_id=company_id, connection_id=connection_id)
    return await repo.list_visible_tables(
        session, company_id=company_id, connection_id=connection_id
    )


async def table_schemas(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    connection_id: uuid.UUID,
    tables: Sequence[str],
    settings: Settings,
) -> list[TableSchema]:
    """Схема запрошенных таблиц — только видимых и без исключённых колонок (ТЗ 9).

    Видимость считается здесь, а не у того, кто спрашивает: иначе правило
    «только `visible_tables`» пришлось бы повторять в каждом модуле, который
    хочет схему, — в каталоге, у ассистента, в анализе.

    Таблица пишется как `схема.таблица` или просто `таблица`; без схемы берётся
    схема подключения по умолчанию.
    """
    connection = await get_connection(session, company_id=company_id, connection_id=connection_id)
    visible = await repo.list_visible_tables(
        session, company_id=company_id, connection_id=connection_id
    )
    default = default_schema_of(connection)
    allowed = {
        (row.schema_name.lower(), row.table_name.lower()): row.excluded_columns for row in visible
    }

    wanted: list[tuple[str, str]] = []
    for name in tables:
        schema, _, table = name.strip().rpartition(".")
        wanted.append(((schema or default).lower(), table.lower()))

    adapter = adapter_for_connection(connection, settings)
    schemas: list[TableSchema] = []
    for schema, table in wanted:
        excluded = allowed.get((schema, table))
        if excluded is None:
            continue
        described = await adapter.describe(schema, table)
        hidden = {column.lower() for column in excluded}
        schemas.append(
            TableSchema(
                schema=described.schema,
                name=described.name,
                comment=described.comment,
                columns=tuple(
                    column for column in described.columns if column.name.lower() not in hidden
                ),
            )
        )
    return schemas


async def limits(session: AsyncSession, company_id: uuid.UUID) -> QueryLimit:
    """Лимиты компании; если их не меняли — строка с умолчаниями."""
    existing = await repo.get_limits(session, company_id)
    if existing is not None:
        return existing
    created = QueryLimit(company_id=company_id)
    session.add(created)
    await session.flush()
    return created


async def set_limits(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    timeout_seconds: int,
    max_result_rows: int,
    max_scanned_bytes: int,
    max_check_bytes: int,
    max_scanned_rows: int,
    max_analysis_rows: int | None = None,
) -> QueryLimit:
    if not TIMEOUT_RANGE[0] <= timeout_seconds <= TIMEOUT_RANGE[1]:
        raise WarehouseError("limits_out_of_range")
    if not ROWS_RANGE[0] <= max_result_rows <= ROWS_RANGE[1]:
        raise WarehouseError("limits_out_of_range")
    if max_scanned_bytes <= 0 or max_check_bytes <= 0 or max_scanned_rows <= 0:
        raise WarehouseError("limits_out_of_range")
    if max_analysis_rows is not None and not 1 <= max_analysis_rows <= ANALYSIS_ROWS_MAX:
        raise WarehouseError("limits_out_of_range")

    current = await limits(session, company_id)
    current.timeout_seconds = timeout_seconds
    current.max_result_rows = max_result_rows
    current.max_scanned_bytes = max_scanned_bytes
    current.max_check_bytes = max_check_bytes
    current.max_scanned_rows = max_scanned_rows
    if max_analysis_rows is not None:
        current.max_analysis_rows = max_analysis_rows
    await session.flush()

    audit.record(
        session,
        action="warehouse.limits.updated",
        object_type="company",
        object_id=company_id,
        company_id=company_id,
        actor_id=actor_id,
        details={
            "timeout_seconds": timeout_seconds,
            "max_result_rows": max_result_rows,
            "max_scanned_bytes": max_scanned_bytes,
            "max_check_bytes": max_check_bytes,
            "max_scanned_rows": max_scanned_rows,
            "max_analysis_rows": current.max_analysis_rows,
        },
    )
    return current


async def check_later(check: ConnectionCheckRun) -> None:
    """Поставить тест в очередь. Только после commit: иначе воркер не найдёт строку."""
    # Импорт здесь: tasks импортирует service, иначе круг.
    from verdict.modules.warehouse.tasks import test_connection

    await test_connection.defer_async(check_id=str(check.id))


async def record_aggregates(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    run_id: uuid.UUID,
    aggregates: dict[str, Any],
) -> QueryRun:
    """Записать агрегаты ответа, посчитанные доменным модулем.

    Сам `warehouse` не знает, что такое «значение метрики»: он знает запрос,
    оценку и факт. Считает агрегаты тот, чей это объект (`catalog`,
    `analysis`), и кладёт их сюда — в журнал, а не в свою таблицу, потому что
    журнал и отвечает на вопрос «что получили» (раздел 14).
    """
    run = await repo.get_run(session, company_id=company_id, run_id=run_id)
    if run is None:
        raise NotFoundError()
    run.result_aggregates = aggregates
    await session.flush()
    return run


async def successful_check(
    session: AsyncSession, *, company_id: uuid.UUID, object_type: str, object_id: uuid.UUID
) -> QueryRun | None:
    """Последняя удачная проверка объекта на данных, если она была."""
    return await repo.last_successful_run(
        session, company_id=company_id, object_type=object_type, object_id=object_id
    )


async def object_runs(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    source: QuerySource,
    limit: int = 20,
) -> list[QueryRun]:
    """Последние запросы объекта — в том числе отклонённые и ещё не выполненные."""
    return await repo.object_runs(
        session,
        company_id=company_id,
        object_type=object_type,
        object_id=object_id,
        source=source,
        limit=limit,
    )


async def done_runs(
    session: AsyncSession, *, company_id: uuid.UUID, object_type: str, object_id: uuid.UUID
) -> list[QueryRun]:
    """Выполненные запросы объекта: по ним видно, откуда взялось число."""
    return await repo.done_runs(
        session, company_id=company_id, object_type=object_type, object_id=object_id
    )


async def list_active_connections(session: AsyncSession, company_id: uuid.UUID) -> list[Connection]:
    """Подключения, на которых можно выполнять запросы (S4b, S5b).

    Статус подключения — дело `warehouse`: кто его завёл, тот и знает, какое
    из них живое. Каталогу остаётся спросить.
    """
    return [
        connection
        for connection in await list_connections(session, company_id)
        if connection.status == ConnectionStatus.ACTIVE
    ]


# Схема по умолчанию для таблиц, написанных без схемы.
_DEFAULT_SCHEMA: dict[Driver, str] = {
    Driver.POSTGRES: "public",
    Driver.CLICKHOUSE: "",  # база подключения
    Driver.BIGQUERY: "",  # датасет из свойств драйвера
}


def default_schema_of(connection: Connection) -> str:
    """Куда относить таблицы, написанные без схемы: `public`, база, датасет."""
    driver = Driver(connection.driver)
    if driver is Driver.POSTGRES:
        return _DEFAULT_SCHEMA[driver]
    if driver is Driver.CLICKHOUSE:
        return connection.database
    return str(connection.options.get("dataset", "")) or connection.database
