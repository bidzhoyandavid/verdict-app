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
from verdict.modules.warehouse.adapters.clickhouse import ClickHouseAdapter
from verdict.modules.warehouse.adapters.postgres import PostgresAdapter
from verdict.modules.warehouse.models import Driver

__all__ = [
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
    """Адаптер по драйверу подключения. BigQuery — шаг 4 этапа 2."""
    match credentials.driver:
        case Driver.POSTGRES:
            return PostgresAdapter(credentials)
        case Driver.CLICKHOUSE:
            return ClickHouseAdapter(credentials)
        case Driver.BIGQUERY:
            raise NotImplementedError("адаптер BigQuery появится на шаге 4 этапа 2")
