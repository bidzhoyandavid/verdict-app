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
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin, TimestampMixin


class Driver(StrEnum):
    POSTGRES = "postgres"
    CLICKHOUSE = "clickhouse"
    BIGQUERY = "bigquery"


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
    # BigQuery: maximumBytesBilled на запрос и потолок на проверку метрики.
    max_scanned_bytes: Mapped[int] = mapped_column(
        BigInteger, default=20 * 1024**3, server_default=str(20 * 1024**3)
    )
    max_check_bytes: Mapped[int] = mapped_column(
        BigInteger, default=2 * 1024**3, server_default=str(2 * 1024**3)
    )

    __table_args__ = (
        CheckConstraint("timeout_seconds BETWEEN 1 AND 3600", name="timeout_range"),
        CheckConstraint("max_result_rows BETWEEN 1 AND 1000000", name="rows_range"),
        CheckConstraint("max_scanned_bytes > 0", name="scanned_bytes_positive"),
        CheckConstraint("max_check_bytes > 0", name="check_bytes_positive"),
    )
