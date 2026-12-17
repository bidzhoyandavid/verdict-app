"""Адаптеры хранилищ: один интерфейс, три СУБД (tech-spec 4)."""

from __future__ import annotations

from verdict.modules.warehouse.adapters.base import (
    Column,
    Credentials,
    Estimate,
    Limits,
    Probe,
    QueryResult,
    Table,
    TableSchema,
    WarehouseAdapter,
    WarehouseError,
    WarehouseTimeout,
)
from verdict.modules.warehouse.adapters.bigquery import BigQueryAdapter
from verdict.modules.warehouse.adapters.clickhouse import ClickHouseAdapter
from verdict.modules.warehouse.adapters.postgres import PostgresAdapter
from verdict.modules.warehouse.models import Driver

__all__ = [
    "BigQueryAdapter",
    "ClickHouseAdapter",
    "Column",
    "Credentials",
    "Estimate",
    "Limits",
    "PostgresAdapter",
    "Probe",
    "QueryResult",
    "Table",
    "TableSchema",
    "WarehouseAdapter",
    "WarehouseError",
    "WarehouseTimeout",
    "adapter_for",
]


def adapter_for(credentials: Credentials) -> WarehouseAdapter:
    """Адаптер по драйверу подключения."""
    match credentials.driver:
        case Driver.POSTGRES:
            return PostgresAdapter(credentials)
        case Driver.CLICKHOUSE:
            return ClickHouseAdapter(credentials)
        case Driver.BIGQUERY:
            return BigQueryAdapter(credentials)
