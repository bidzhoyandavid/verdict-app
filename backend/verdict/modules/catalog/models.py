"""Каталог метрик и библиотека примеров запросов (M1–M4, N11, правило 15.2).

Две пары таблиц устроены одинаково: объект хранит то, что живёт («как
называется», «кто завёл», «жив ли»), версия — то, что замораживается (SQL и
диалект). Версии append-only: их не правят ни сервис, ни запрос в обход — это
запрещает триггер базы. Проверенная версия остаётся как есть навсегда, потому
что на неё ссылаются одобренные планы тестов (раздел 14).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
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


class MetricUnit(StrEnum):
    """Единица наблюдения: на чём считается метрика (S4b-1)."""

    USER = "user"
    SESSION = "session"
    ORDER = "order"
    OTHER = "other"


class MetricType(StrEnum):
    """Тип метрики: от него зависит критерий и метод на этапах 4 и 7."""

    PROPORTION = "proportion"
    MEAN = "mean"
    RATIO = "ratio"


class MetricDirection(StrEnum):
    """«Хорошо — выше или ниже»: без этого вывод теста нельзя прочитать."""

    UP = "up"
    DOWN = "down"


class CatalogStatus(StrEnum):
    """Жизнь объекта каталога, а не его SQL.

    `proposed` — предложение продакта, ждёт владельца или аналитика (раздел 16);
    `archived` — мягкое удаление: история и ссылки одобренных тестов целы.
    """

    PROPOSED = "proposed"
    ACTIVE = "active"
    ARCHIVED = "archived"


class SqlStatus(StrEnum):
    """Статус SQL из S4 — вывод из версий, а не колонка.

    Хранить его рядом с версиями значило бы держать два источника правды:
    добавили версию — и колонка врёт до следующего сохранения.
    """

    NO_SQL = "no_sql"
    NEEDS_CHECK = "needs_check"
    VERIFIED = "verified"


def _check_in(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class Metric(IdMixin, TimestampMixin, Base):
    """Метрика компании (M1): что считаем и как её читать."""

    __tablename__ = "metric"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    name: Mapped[str] = mapped_column(String(200))
    # Синонимы: по ним ассистент узнаёт метрику в словах продакта (`search_metrics`).
    aliases: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    definition: Mapped[str] = mapped_column(Text, default="", server_default="")
    unit: Mapped[str] = mapped_column(String(20))
    metric_type: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default=CatalogStatus.ACTIVE)

    created_by: Mapped[uuid.UUID | None] = mapped_column()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("unit", MetricUnit), name="unit"),
        CheckConstraint(_check_in("metric_type", MetricType), name="metric_type"),
        CheckConstraint(_check_in("direction", MetricDirection), name="direction"),
        CheckConstraint(_check_in("status", CatalogStatus), name="status"),
        CheckConstraint(
            "status <> 'archived' OR archived_at IS NOT NULL", name="archived_without_date"
        ),
        # Цель составного внешнего ключа версий: версия чужой компании невозможна.
        UniqueConstraint("id", "company_id", name="uq_metric_id_company"),
        Index("uq_metric_company_name_lower", "company_id", func.lower(name), unique=True),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_metric_created_by",
            ondelete="SET NULL",
        ),
        Index("ix_metric_company", "company_id"),
    )


class MetricVersion(IdMixin, Base):
    """Версия эталонного SQL метрики (M2, N11).

    Номера идут подряд с единицы. Изменение SQL — новая строка, а не правка
    этой: на прежнюю ссылаются одобренные планы (правило 15.2).
    """

    __tablename__ = "metric_version"

    metric_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    number: Mapped[int] = mapped_column(Integer)
    sql: Mapped[str] = mapped_column(Text)
    dialect: Mapped[str] = mapped_column(String(20))
    # На каком подключении писали и проверяли: у метрики оно не обязательно —
    # SQL можно написать и без подключения, но проверить нельзя (S4).
    connection_id: Mapped[uuid.UUID | None] = mapped_column()
    # Параметры шаблона, найденные разбором: {start}, {end}, {experiment}…
    params: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")

    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # «Отметить проверенным» — только аналитик (раздел 16) и только после
    # удачной проверки на данных именно этой версии.
    verified_by: Mapped[uuid.UUID | None] = mapped_column()
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint(
            "(verified_by IS NULL) = (verified_at IS NULL)", name="verified_both_or_none"
        ),
        UniqueConstraint("metric_id", "number", name="uq_metric_version_metric_number"),
        UniqueConstraint("id", "company_id", name="uq_metric_version_id_company"),
        ForeignKeyConstraint(
            ["metric_id", "company_id"],
            ["metric.id", "metric.company_id"],
            name="fk_metric_version_metric",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_metric_version_created_by",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["verified_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_metric_version_verified_by",
            ondelete="SET NULL",
        ),
        Index("ix_metric_version_metric", "metric_id"),
    )


class QueryExample(IdMixin, TimestampMixin, Base):
    """Пример запроса компании (M3): образец, по которому ассистент пишет SQL."""

    __tablename__ = "query_example"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    title: Mapped[str] = mapped_column(String(200))
    # Подключение обязательно (S5b): без него неизвестен диалект и негде проверить.
    connection_id: Mapped[uuid.UUID] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default=CatalogStatus.ACTIVE)
    # Откуда пришёл: «предложен» бывает и из исправлений в тесте (M4).
    origin: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    created_by: Mapped[uuid.UUID | None] = mapped_column()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("status", CatalogStatus), name="status"),
        CheckConstraint(
            "status <> 'archived' OR archived_at IS NOT NULL", name="archived_without_date"
        ),
        UniqueConstraint("id", "company_id", name="uq_query_example_id_company"),
        Index("uq_query_example_company_title_lower", "company_id", func.lower(title), unique=True),
        ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_query_example_connection",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_example_created_by",
            ondelete="SET NULL",
        ),
        Index("ix_query_example_company", "company_id"),
    )


class QueryExampleVersion(IdMixin, Base):
    """Версия примера запроса (N11).

    `when_to_use` живёт в версии, а не в объекте: это текст, который читает
    ассистент, и менять его у одобренного теста задним числом нельзя.
    """

    __tablename__ = "query_example_version"

    example_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    number: Mapped[int] = mapped_column(Integer)
    when_to_use: Mapped[str] = mapped_column(Text)
    sql: Mapped[str] = mapped_column(Text)
    dialect: Mapped[str] = mapped_column(String(20))
    # Таблицы определяет разбор запроса, а не человек.
    tables: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    params: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")

    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    verified_by: Mapped[uuid.UUID | None] = mapped_column()
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint(
            "(verified_by IS NULL) = (verified_at IS NULL)", name="verified_both_or_none"
        ),
        UniqueConstraint("example_id", "number", name="uq_query_example_version_example_number"),
        UniqueConstraint("id", "company_id", name="uq_query_example_version_id_company"),
        ForeignKeyConstraint(
            ["example_id", "company_id"],
            ["query_example.id", "query_example.company_id"],
            name="fk_query_example_version_example",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_example_version_created_by",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["verified_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_example_version_verified_by",
            ondelete="SET NULL",
        ),
        Index("ix_query_example_version_example", "example_id"),
    )
