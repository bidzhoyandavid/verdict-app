"""Общий интерфейс адаптеров хранилищ (tech-spec 4).

Адаптер знает только про своё хранилище: соединиться, перечислить таблицы,
прочитать схему, оценить запрос и выполнить его с лимитами. Разбор SQL
(`sqlguard`), лимиты компании и журнал — не его забота.

Наружу адаптер отдаёт схему и агрегаты. Строки данных не возвращаются никуда,
кроме исполнителя запросов, который сворачивает их по лимиту (ТЗ 9).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from verdict.core.errors import AppError, register_messages
from verdict.modules.warehouse.models import Driver

register_messages(
    {
        "warehouse_unreachable": {
            "ru": "Хранилище не отвечает. Проверьте адрес, порт и сеть.",
            "en": "The warehouse is not responding. Check the host, port and network.",
        },
        "warehouse_auth_failed": {
            "ru": "Хранилище не принимает пользователя или пароль.",
            "en": "The warehouse rejected the user or password.",
        },
        "warehouse_query_failed": {
            "ru": "Хранилище отклонило запрос.",
            "en": "The warehouse rejected the query.",
        },
        "warehouse_timeout": {
            "ru": "Запрос не уложился в отведённое время.",
            "en": "The query exceeded the time limit.",
        },
    }
)


class WarehouseError(AppError):
    status_code = 502


class WarehouseTimeout(WarehouseError):
    status_code = 504

    def __init__(self, details: dict[str, Any] | None = None) -> None:
        super().__init__("warehouse_timeout", details)


@dataclass(frozen=True, slots=True)
class Credentials:
    """Чем соединяться. Секрет приходит расшифрованным и живёт только здесь."""

    driver: Driver
    host: str
    port: int | None
    database: str
    username: str
    secret: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Limits:
    """Лимиты компании на один запрос (правило 15.1)."""

    timeout_seconds: int = 30
    max_result_rows: int = 10_000
    max_scanned_bytes: int = 20 * 1024**3


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    type: str
    comment: str = ""
    nullable: bool = True


@dataclass(frozen=True, slots=True)
class Table:
    schema: str
    name: str
    comment: str = ""


@dataclass(frozen=True, slots=True)
class TableSchema:
    schema: str
    name: str
    comment: str
    columns: tuple[Column, ...]


@dataclass(frozen=True, slots=True)
class Estimate:
    """Оценка до выполнения: по ней решают, пускать ли запрос (правило 15.1)."""

    rows: int | None = None
    cost: float | None = None
    bytes_scanned: int | None = None
    # Как хранилище объяснило оценку: план, партиции, байты. Для экрана и журнала.
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    # Строк пришло больше лимита: показанное — не весь ответ хранилища.
    truncated: bool = False
    elapsed_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class Probe:
    """Итог «Теста подключения»: что ответило хранилище (D3)."""

    ok: bool
    read_only: bool
    server_version: str = ""
    schemas: int = 0
    tables: int = 0
    warnings: tuple[str, ...] = ()
    error: str = ""


class WarehouseAdapter(Protocol):
    """Один интерфейс на три СУБД: PostgreSQL, ClickHouse, BigQuery.

    `params` — значения шаблона (`warehouse/template.py`). Адаптер связывает их
    средствами драйвера: в текст запроса значение не попадает никогда.
    """

    async def probe(self) -> Probe: ...

    async def list_tables(self) -> list[Table]: ...

    async def describe(self, schema: str, table: str) -> TableSchema: ...

    async def catalog(self) -> list[TableSchema]: ...

    async def estimate(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> Estimate: ...

    async def execute(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> QueryResult: ...
