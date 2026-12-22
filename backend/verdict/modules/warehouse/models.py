from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin, TimestampMixin


class Driver(StrEnum):
    POSTGRES = "postgres"
    CLICKHOUSE = "clickhouse"
    BIGQUERY = "bigquery"


class QueryStatus(StrEnum):
    """Жизнь запроса: оценили → (ждём подтверждения) → выполнили."""

    ESTIMATED = "estimated"
    # Оценка выше лимита компании: нужен человек с правом (правило 15.1).
    NEEDS_CONFIRMATION = "needs_confirmation"
    CONFIRMED = "confirmed"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    # Отклонён до хранилища: разбор SQL или отказ человека.
    REFUSED = "refused"


class QuerySource(StrEnum):
    """Откуда пришёл запрос — для журнала и разбора (ТЗ 9)."""

    CONNECTION_CHECK = "connection_check"
    METRIC_CHECK = "metric_check"
    ASSISTANT = "assistant"
    ANALYSIS = "analysis"
    # Базовые значения теста: правка SQL аналитиком на проверке (R4).
    BASELINE = "baseline"
    # Проверка назначений теста: запрос собирает код по полям плана (этап 7).
    ASSIGNMENT_CHECK = "assignment_check"


class CheckStatus(StrEnum):
    """«Тест подключения» идёт в воркере: api ставит задачу и ждёт результата."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class ConnectionStatus(StrEnum):
    ACTIVE = "active"
    # Доступ отозван (D7): секрет стёрт, запросы запрещены, история остаётся.
    REVOKED = "revoked"


def _check_in(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class Connection(IdMixin, TimestampMixin, Base):
    """Подключение компании к своему хранилищу — только на чтение (S3).

    Секрет (пароль или JSON-ключ сервисного аккаунта) лежит зашифрованным
    в `secret_encrypted`; в ответы API и в журналы он не попадает никогда.
    """

    __tablename__ = "warehouse_connection"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    name: Mapped[str] = mapped_column(String(200))
    driver: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=ConnectionStatus.ACTIVE)

    host: Mapped[str] = mapped_column(String(255), default="", server_default="")
    port: Mapped[int | None] = mapped_column(Integer)
    database: Mapped[str] = mapped_column(String(200), default="", server_default="")
    username: Mapped[str] = mapped_column(String(200), default="", server_default="")
    secret_encrypted: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Свойства драйвера, SSL и SSH-туннель (открытый вопрос 2 tech-spec): поля
    # заложены, чтобы подключение не пересоздавать, когда дойдут руки.
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    # Итог последнего «Теста подключения» — без секретов: версия сервера, права,
    # число схем и таблиц, предупреждения о колонках с персональными данными.
    tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    test_ok: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    test_report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    created_by: Mapped[uuid.UUID | None] = mapped_column()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("driver", Driver), name="driver"),
        CheckConstraint(_check_in("status", ConnectionStatus), name="status"),
        # Отозванное подключение без секрета: проверка не даёт «отозвать» наполовину.
        CheckConstraint(
            "status <> 'revoked' OR (secret_encrypted = '' AND revoked_at IS NOT NULL)",
            name="revoked_without_secret",
        ),
        # Цель составного внешнего ключа видимых таблиц.
        UniqueConstraint("id", "company_id", name="uq_warehouse_connection_id_company"),
        Index(
            "uq_warehouse_connection_company_name_lower",
            "company_id",
            func.lower(name),
            unique=True,
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_warehouse_connection_created_by",
            ondelete="SET NULL",
        ),
        Index("ix_warehouse_connection_company", "company_id"),
    )


class VisibleTable(Base):
    """Таблица, которую Verdict видит в этом подключении (D4).

    Чего здесь нет — того для продукта не существует: ни в схеме для ассистента,
    ни в разборе SQL. Отдельные колонки исключаются списком `excluded_columns`.
    """

    __tablename__ = "warehouse_visible_table"

    connection_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    schema_name: Mapped[str] = mapped_column(String(200), primary_key=True)
    table_name: Mapped[str] = mapped_column(String(200), primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column()
    excluded_columns: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # Составной ключ: база сама не даст привязать таблицу к подключению
        # чужой компании (тот же приём, что в командах org).
        ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_warehouse_visible_table_connection",
            ondelete="CASCADE",
        ),
        Index("ix_warehouse_visible_table_company", "company_id"),
    )


class QueryLimit(TimestampMixin, Base):
    """Лимиты компании на один запрос (правило 15.1, N10).

    Лимиты общие для всех подключений компании: на подключении они разъехались
    бы между собой, а правило 15.1 говорит про «лимит компании».
    """

    __tablename__ = "warehouse_limit"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"), primary_key=True)
    # PostgreSQL statement_timeout, ClickHouse max_execution_time.
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    # Сколько строк забираем из хранилища: результат всё равно сворачивается в агрегаты.
    max_result_rows: Mapped[int] = mapped_column(Integer, default=10_000, server_default="10000")
    # Анализ забирает строку на единицу (этап 7): строк больше, чем у любого
    # другого запроса, и держит их воркер только в памяти — отсюда свой потолок.
    max_analysis_rows: Mapped[int] = mapped_column(
        Integer, default=2_000_000, server_default="2000000"
    )
    # BigQuery: maximumBytesBilled на запрос и потолок на проверку метрики.
    max_scanned_bytes: Mapped[int] = mapped_column(
        BigInteger, default=20 * 1024**3, server_default=str(20 * 1024**3)
    )
    max_check_bytes: Mapped[int] = mapped_column(
        BigInteger, default=2 * 1024**3, server_default=str(2 * 1024**3)
    )

    # Сколько строк хранилище вправе прочитать по оценке (PostgreSQL, ClickHouse).
    max_scanned_rows: Mapped[int] = mapped_column(
        BigInteger, default=50_000_000, server_default="50000000"
    )

    __table_args__ = (
        CheckConstraint("timeout_seconds BETWEEN 1 AND 3600", name="timeout_range"),
        CheckConstraint("max_scanned_rows > 0", name="scanned_rows_positive"),
        CheckConstraint("max_result_rows BETWEEN 1 AND 1000000", name="rows_range"),
        CheckConstraint("max_analysis_rows BETWEEN 1 AND 20000000", name="analysis_rows_range"),
        CheckConstraint("max_scanned_bytes > 0", name="scanned_bytes_positive"),
        CheckConstraint("max_check_bytes > 0", name="check_bytes_positive"),
    )


class QueryRun(IdMixin, Base):
    """Журнал запросов к хранилищу клиента (правило 15.1, ТЗ 9).

    Пишется на каждый запрос, в том числе отклонённый: журнал отвечает на вопрос
    «что пытались выполнить», а не только «что выполнили». Текст SQL хранится,
    строки данных — никогда: из ответа остаются только число строк и время.
    """

    __tablename__ = "query_run"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    connection_id: Mapped[uuid.UUID | None] = mapped_column()
    source: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    sql: Mapped[str] = mapped_column(Text)
    # Текст до подстановки: его правят и сохраняют в библиотеку. В `sql` на
    # месте `{start}` уже стоит местозаполнитель драйвера.
    sql_template: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Значения шаблона, связанные драйвером ({start}, {end}, {experiment}…).
    # Это границы периода и идентификатор теста, а не строки данных: по ним
    # потом видно, что именно считали, иначе текст запроса в журнале немой.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Кто запустил и кто подтвердил дорогой запрос — разные люди (правило 15.1).
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column()
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    estimate_rows: Mapped[int | None] = mapped_column(BigInteger)
    estimate_bytes: Mapped[int | None] = mapped_column(BigInteger)
    estimate_cost: Mapped[float | None] = mapped_column(Float)
    estimate_details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    over_limit: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    # Что проверяли: версия метрики, версия примера, позже — тест (раздел 14).
    # Пара, а не внешний ключ: объекты разных таблиц, и журнал переживает их.
    object_type: Mapped[str] = mapped_column(String(40), default="", server_default="")
    object_id: Mapped[uuid.UUID | None] = mapped_column()

    result_rows: Mapped[int | None] = mapped_column(Integer)
    result_truncated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Структура ответа: имена и типы колонок. Значений здесь нет (ТЗ 9).
    result_shape: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Агрегаты, которые посчитал код: число единиц, значение метрики, пропуски.
    result_aggregates: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str] = mapped_column(String(60), default="", server_default="")
    error_detail: Mapped[str] = mapped_column(Text, default="", server_default="")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("status", QueryStatus), name="status"),
        CheckConstraint(_check_in("source", QuerySource), name="source"),
        # Подтверждение — это и кто, и когда: половинчатой записи не бывает.
        CheckConstraint(
            "(confirmed_by IS NULL) = (confirmed_at IS NULL)", name="confirmed_both_or_none"
        ),
        # Ссылка без типа и тип без ссылки одинаково бесполезны.
        CheckConstraint("(object_type = '') = (object_id IS NULL)", name="object_both_or_none"),
        Index(
            "ix_query_run_object",
            "object_type",
            "object_id",
            postgresql_where=text("object_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_query_run_connection",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["actor_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_run_actor",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["confirmed_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_run_confirmed_by",
            ondelete="SET NULL",
        ),
        Index("ix_query_run_company_created", "company_id", "created_at"),
    )


class ConnectionCheckRun(IdMixin, Base):
    """Запуск «Теста подключения» (S3, D3).

    Введённое на экране живёт здесь до сохранения подключения: секрет сразу
    зашифрован, наружу не возвращается, а соединяется с хранилищем воркер —
    api наружу не ходит (tech-spec 4). В `report` — итог теста и каталог
    таблиц с колонками: по нему экран даёт выбрать видимые таблицы.
    """

    __tablename__ = "warehouse_connection_check"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    # Подключение, которое правят; при заведении нового — пусто.
    connection_id: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default=CheckStatus.PENDING)

    driver: Mapped[str] = mapped_column(String(20))
    host: Mapped[str] = mapped_column(String(255), default="", server_default="")
    port: Mapped[int | None] = mapped_column(Integer)
    database: Mapped[str] = mapped_column(String(200), default="", server_default="")
    username: Mapped[str] = mapped_column(String(200), default="", server_default="")
    secret_encrypted: Mapped[str] = mapped_column(Text, default="", server_default="")
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("driver", Driver), name="driver"),
        CheckConstraint(_check_in("status", CheckStatus), name="status"),
        UniqueConstraint("id", "company_id", name="uq_warehouse_connection_check_id_company"),
        ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_warehouse_connection_check_connection",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["actor_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_warehouse_connection_check_actor",
            ondelete="SET NULL",
        ),
        Index("ix_warehouse_connection_check_company", "company_id", "created_at"),
    )
