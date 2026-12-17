"""Адаптер BigQuery против записанных ответов (ТЗ 17.4, правило 15.1).

Живого проекта в проверках нет: эмулятора BigQuery не существует, а настоящий
стоит денег. Адаптер разговаривает с узким портом, поэтому записи хватает,
чтобы проверить его поведение — живая проверка делается руками перед пилотом.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from verdict.modules.warehouse.adapters import Credentials, Limits, WarehouseError, WarehouseTimeout
from verdict.modules.warehouse.adapters.bigquery import WRITE_PERMISSIONS, BigQueryAdapter
from verdict.modules.warehouse.adapters.bigquery_fake import (
    BigQueryRecording,
    RecordedBigQueryClient,
    UnknownQueryError,
)
from verdict.modules.warehouse.models import Driver

pytestmark = pytest.mark.stage_2

RECORDING = Path(__file__).resolve().parents[1] / "bigquery_recordings" / "stage_2_shop.json"
LIMITS = Limits(timeout_seconds=10, max_result_rows=3, max_scanned_bytes=100 * 1024**2)

CREDENTIALS = Credentials(
    driver=Driver.BIGQUERY,
    host="",
    port=None,
    database="verdict-demo",
    username="verdict-ro@verdict-demo.iam.gserviceaccount.com",
    secret='{"type": "service_account", "project_id": "verdict-demo"}',
)


def adapter(**changes: object) -> tuple[BigQueryAdapter, RecordedBigQueryClient]:
    recording = BigQueryRecording.from_file(RECORDING).model_copy(update=changes)
    client = RecordedBigQueryClient(recording)
    return BigQueryAdapter(CREDENTIALS, client), client


async def test_probe_sees_read_only_service_account() -> None:
    bigquery, _ = adapter()
    probe = await bigquery.probe()
    assert probe.ok
    assert probe.read_only
    assert probe.tables == 2
    assert probe.schemas == 1
    assert "verdict-demo" in probe.server_version


async def test_probe_marks_account_that_can_write() -> None:
    bigquery, _ = adapter(permissions=["bigquery.tables.updateData"])
    probe = await bigquery.probe()
    assert probe.ok
    assert not probe.read_only


@pytest.mark.parametrize("permission", WRITE_PERMISSIONS)
async def test_every_write_permission_blocks_saving(permission: str) -> None:
    bigquery, _ = adapter(permissions=[permission])
    assert not (await bigquery.probe()).read_only


async def test_probe_reports_personal_data_columns() -> None:
    bigquery, _ = adapter()
    probe = await bigquery.probe()
    warnings = " ".join(probe.warnings)
    assert "shop.users" in warnings
    assert "email" in warnings
    assert "phone" in warnings


async def test_describe_reads_schema_with_comments() -> None:
    bigquery, _ = adapter()
    described = await bigquery.describe("shop", "users")
    assert described.comment == "Покупатели"
    columns = {column.name: column for column in described.columns}
    assert columns["id"].type == "INT64"
    assert not columns["id"].nullable
    assert columns["country"].comment.startswith("Код страны")


async def test_describe_of_unknown_table_is_not_found() -> None:
    bigquery, _ = adapter()
    with pytest.raises(WarehouseError) as error:
        await bigquery.describe("shop", "nope")
    assert error.value.code == "not_found"


async def test_estimate_returns_bytes_of_dry_run() -> None:
    """Оценка BigQuery — байты к прочтению: по ним берутся деньги (правило 15.1)."""
    bigquery, _ = adapter()
    estimate = await bigquery.estimate("SELECT count(*) FROM shop.orders", LIMITS)
    assert estimate.bytes_scanned == 1024**2
    assert estimate.details["max_scanned_bytes"] == LIMITS.max_scanned_bytes


async def test_estimate_does_not_run_the_query() -> None:
    bigquery, client = adapter()
    await bigquery.estimate("SELECT count(*) FROM shop.orders", LIMITS)
    assert client.asked == ["SELECT count(*) FROM shop.orders"]


async def test_execute_returns_rows_within_limit() -> None:
    bigquery, _ = adapter()
    result = await bigquery.execute("SELECT count(*) FROM shop.orders", LIMITS)
    assert result.columns == ("f0_",)
    assert result.rows == ((5000,),)
    assert not result.truncated


async def test_result_is_cut_to_the_limit() -> None:
    bigquery, _ = adapter()
    result = await bigquery.execute("SELECT id FROM shop.orders", LIMITS)
    assert len(result.rows) == 3
    assert result.truncated


async def test_query_over_the_byte_limit_is_refused() -> None:
    """`maximumBytesBilled`: BigQuery не выполняет запрос, а отклоняет его."""
    bigquery, _ = adapter()
    with pytest.raises(WarehouseError) as error:
        await bigquery.execute("SELECT * FROM shop.events_raw", LIMITS)
    assert error.value.code == "warehouse_query_failed"
    assert error.value.details["reason"] == "maximumBytesBilled exceeded"


async def test_timeout_is_reported_as_timeout() -> None:
    bigquery, _ = adapter()
    with pytest.raises(WarehouseTimeout):
        await bigquery.execute("SELECT count(*) FROM shop.slow", LIMITS)


async def test_unknown_query_fails_the_test() -> None:
    """Запись — не заглушка: неизвестный запрос роняет тест, а не возвращает пусто."""
    bigquery, _ = adapter()
    with pytest.raises(UnknownQueryError):
        await bigquery.execute("SELECT 1", LIMITS)
