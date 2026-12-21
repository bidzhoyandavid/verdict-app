"""Схемы API подключений к хранилищу (S3).

Секрет входит и больше никогда не выходит: в ответах его нет ни в каком виде —
ни в подключении, ни в отчёте теста.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from verdict.modules.warehouse.models import CheckStatus, Driver

Name = Field(max_length=200)
Secret = Field(default="", max_length=8000, repr=False)


class ConnectionIn(BaseModel):
    """Поля формы подключения. Пароль или ключ — в `secret`."""

    driver: Driver
    host: str = Field(default="", max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = Field(default="", max_length=200)
    username: str = Field(default="", max_length=200)
    secret: str = Secret
    # Для BigQuery: dataset, location. Для остальных — пусто.
    options: dict[str, str] = Field(default_factory=dict)


class ConnectionSaveIn(BaseModel):
    """Сохранение подключения: имя и успешный тест.

    Поля соединения берутся из самого теста — сохранить можно только то, что
    проверено (правило 15.2), поэтому второй раз их не присылают.
    """

    name: str = Name
    check_id: uuid.UUID


class ColumnOut(BaseModel):
    name: str
    type: str
    comment: str = ""


class CatalogTableOut(BaseModel):
    schema_name: str = Field(alias="schema")
    table: str
    comment: str = ""
    columns: list[ColumnOut] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class CheckReportOut(BaseModel):
    """Что показывает экран после теста: итог, предупреждения и каталог таблиц."""

    ok: bool = False
    read_only: bool = False
    server_version: str = ""
    schemas: int = 0
    tables: int = 0
    warnings: list[str] = Field(default_factory=list)
    error: str = ""
    catalog: list[CatalogTableOut] = Field(default_factory=list)


class CheckOut(BaseModel):
    id: uuid.UUID
    status: CheckStatus
    driver: Driver
    report: CheckReportOut
    created_at: datetime
    finished_at: datetime | None = None


class ConnectionOut(BaseModel):
    id: uuid.UUID
    name: str
    driver: Driver
    host: str
    port: int | None
    database: str
    username: str
    status: str
    options: dict[str, str] = Field(default_factory=dict)
    tested_at: datetime | None = None
    test_ok: bool = False
    test_report: CheckReportOut = Field(default_factory=CheckReportOut)
    visible_tables: int = 0
    created_at: datetime


class ConnectionsOut(BaseModel):
    connections: list[ConnectionOut]


class VisibleTableIn(BaseModel):
    schema_name: str = Field(alias="schema", max_length=200)
    table: str = Field(max_length=200)
    excluded_columns: list[str] = Field(default_factory=list, max_length=200)

    model_config = {"populate_by_name": True}


class VisibleTablesIn(BaseModel):
    """Список видимых таблиц целиком: что не прислали — больше не видно."""

    tables: list[VisibleTableIn] = Field(max_length=500)


class VisibleTablesOut(BaseModel):
    tables: list[VisibleTableIn]


class LimitsIn(BaseModel):
    """Лимиты компании на запрос (S3, правило 15.1)."""

    timeout_seconds: int = Field(ge=1, le=3600)
    max_result_rows: int = Field(ge=1, le=1_000_000)
    max_scanned_rows: int = Field(ge=1)
    max_scanned_bytes: int = Field(ge=1)
    max_check_bytes: int = Field(ge=1)
    # Строки на единицу для анализа (этап 7). Не прислали — остаётся прежний.
    max_analysis_rows: int | None = Field(default=None, ge=1, le=20_000_000)


class LimitsOut(LimitsIn):
    max_analysis_rows: int
