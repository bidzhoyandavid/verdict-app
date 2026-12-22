"""Файлы-источники анализа (D1, этап 7): CSV или Parquet вместо хранилища.

Файл лежит в хранилище файлов (диск или S3, `FILES_BACKEND`), в базе — только
описание: имя, размер, колонки и то, какая колонка что значит. Строки файла
читает только воркер анализа и только в памяти: в базу Verdict и в модель они
не попадают, как и строки хранилища клиента (ТЗ 9).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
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

from verdict.core.db import Base, IdMixin


class FileFormat(StrEnum):
    CSV = "csv"
    PARQUET = "parquet"


class Dataset(IdMixin, Base):
    """Загруженный файл теста и сопоставление его колонок с планом."""

    __tablename__ = "dataset"

    company_id: Mapped[uuid.UUID] = mapped_column()
    test_id: Mapped[uuid.UUID] = mapped_column()
    filename: Mapped[str] = mapped_column(String(255))
    file_format: Mapped[str] = mapped_column(String(10))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # Путь внутри хранилища файлов; наружу не отдаётся.
    storage_key: Mapped[str] = mapped_column(Text)
    rows: Mapped[int] = mapped_column(Integer)
    # Имя и тип каждой колонки — без значений.
    columns: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Роль → колонка файла: unit_id, variant, сегменты и значения метрик.
    column_map: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "file_format IN (" + ", ".join(f"'{item.value}'" for item in FileFormat) + ")",
            name="file_format",
        ),
        CheckConstraint("size_bytes >= 0 AND rows >= 0", name="sizes_positive"),
        # Составной ключ — для ссылок с проверкой компании (как у версий плана).
        UniqueConstraint("id", "test_id", "company_id", name="uq_dataset_id_test_company"),
        ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_dataset_test"
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_dataset_created_by",
        ),
        Index("ix_dataset_test_created", "test_id", "created_at"),
    )
