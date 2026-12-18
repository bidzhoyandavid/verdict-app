"""Адаптеры PostgreSQL и ClickHouse против живых витрин (ТЗ D3, D5, D6, правило 15.1).

Витрины поднимает deploy/compose.test.yml (в CI — сервисы GitHub Actions):
схема `shop` с пользователями, заказами, назначениями и событиями, плюс
пользователь `verdict_ro` только на чтение.
"""

from __future__ import annotations

import psycopg
import pytest

from tests.conftest import (
    WAREHOUSE_CH_HOST,
    WAREHOUSE_CH_PORT,
    WAREHOUSE_DATABASE,
    WAREHOUSE_PASSWORD,
    WAREHOUSE_PG_HOST,
    WAREHOUSE_PG_PORT,
)
from verdict.modules.warehouse.adapters import (
    BigQueryAdapter,
    ClickHouseAdapter,
    Credentials,
    Limits,
    PostgresAdapter,
    WarehouseError,
    WarehouseTimeout,
    adapter_for,
)
from verdict.modules.warehouse.models import Driver

pytestmark = pytest.mark.stage_2

LIMITS = Limits(timeout_seconds=10, max_result_rows=100)


def pg(*, username: str = "verdict_ro", secret: str = WAREHOUSE_PASSWORD) -> PostgresAdapter:
    return PostgresAdapter(
        Credentials(
            driver=Driver.POSTGRES,
            host=WAREHOUSE_PG_HOST,
            port=WAREHOUSE_PG_PORT,
            database=WAREHOUSE_DATABASE,
            username=username,
            secret=secret,
        )
    )


def ch(*, username: str = "verdict_ro", secret: str = WAREHOUSE_PASSWORD) -> ClickHouseAdapter:
    return ClickHouseAdapter(
        Credentials(
            driver=Driver.CLICKHOUSE,
            host=WAREHOUSE_CH_HOST,
            port=WAREHOUSE_CH_PORT,
            database=WAREHOUSE_DATABASE,
            username=username,
            secret=secret,
            options={"secure": False},
        )
    )


# --- PostgreSQL ---------------------------------------------------------------------


async def test_pg_probe_sees_read_only_user_and_tables() -> None:
    probe = await pg().probe()
    assert probe.ok
    assert probe.read_only
    assert probe.server_version.startswith("16")
    assert probe.tables >= 3


async def test_pg_probe_marks_writable_user() -> None:
    """S3: владельцу базы сохранять подключение нельзя — он умеет писать."""
    probe = await pg(username="shop", secret="shop").probe()
    assert probe.ok
    assert not probe.read_only


async def test_pg_probe_reports_personal_data_columns() -> None:
    probe = await pg().probe()
    warnings = " ".join(probe.warnings)
    assert "shop.users" in warnings
    assert "email" in warnings
    assert "phone" in warnings


async def test_pg_probe_fails_on_bad_password() -> None:
    probe = await pg(secret="wrong").probe()
    assert not probe.ok
    assert probe.error == "warehouse_auth_failed"


async def test_pg_probe_fails_when_unreachable() -> None:
    adapter = PostgresAdapter(
        Credentials(
            driver=Driver.POSTGRES,
            host="127.0.0.1",
            port=1,
            database="shop",
            username="verdict_ro",
            secret=WAREHOUSE_PASSWORD,
        ),
        connect_timeout=2,
    )
    probe = await adapter.probe()
    assert not probe.ok
    assert probe.error == "warehouse_unreachable"


async def test_pg_lists_tables_and_reads_schema() -> None:
    tables = await pg().list_tables()
    assert ("shop", "orders") in [(table.schema, table.name) for table in tables]

    described = await pg().describe("shop", "users")
    assert described.comment == "Покупатели"
    columns = {column.name: column for column in described.columns}
    assert columns["id"].type == "bigint"
    assert columns["country"].comment.startswith("Код страны")


async def test_pg_estimate_before_execute() -> None:
    estimate = await pg().estimate("SELECT * FROM shop.orders", LIMITS)
    assert estimate.rows is not None
    assert estimate.rows > 1000
    assert estimate.cost is not None
    assert estimate.cost > 0


async def test_pg_execute_returns_rows_within_limit() -> None:
    result = await pg().execute("SELECT count(*) FROM shop.orders", LIMITS)
    assert result.columns == ("count",)
    assert result.rows[0][0] == 5000
    assert not result.truncated


async def test_pg_result_is_cut_to_the_limit() -> None:
    result = await pg().execute("SELECT id FROM shop.orders", Limits(max_result_rows=10))
    assert len(result.rows) == 10
    assert result.truncated


async def test_pg_timeout_is_enforced_by_the_database() -> None:
    with pytest.raises(WarehouseTimeout):
        await pg().execute(
            "SELECT count(*) FROM generate_series(1, 2000000000)", Limits(timeout_seconds=1)
        )


async def test_pg_write_is_refused_by_the_database() -> None:
    """Второй рубеж: даже если запрос минует guard, база его не выполнит."""
    with pytest.raises(WarehouseError) as error:
        await pg().execute(
            "INSERT INTO shop.orders (id, user_id, amount, status, created_at) "
            "VALUES (999999, 1, 1, 'paid', now())",
            LIMITS,
        )
    assert error.value.code == "warehouse_query_failed"


# --- ClickHouse ---------------------------------------------------------------------


async def test_ch_probe_sees_read_only_user_and_tables() -> None:
    probe = await ch().probe()
    assert probe.ok
    assert probe.read_only
    assert probe.server_version
    assert probe.tables >= 1


async def test_ch_probe_marks_writable_user() -> None:
    probe = await ch(username="shop", secret="shop").probe()
    assert probe.ok
    assert not probe.read_only


async def test_ch_probe_fails_on_bad_password() -> None:
    probe = await ch(secret="wrong").probe()
    assert not probe.ok
    assert probe.error == "warehouse_auth_failed"


async def test_ch_lists_tables_and_reads_schema() -> None:
    tables = await ch().list_tables()
    assert ("shop", "events") in [(table.schema, table.name) for table in tables]

    described = await ch().describe("shop", "events")
    assert described.comment == "События продукта"
    columns = {column.name: column for column in described.columns}
    assert columns["name"].comment == "Название события"
    assert columns["ts"].type == "DateTime"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) FROM shop.orders",
        # Фильтр оставит почти ничего, но прочитать придётся всю таблицу.
        "SELECT avg(amount) FROM shop.orders WHERE status = 'no such status'",
    ],
)
async def test_pg_estimate_counts_rows_read_not_returned(sql: str) -> None:
    estimate = await pg().estimate(sql, LIMITS)
    assert estimate.rows is not None
    assert estimate.rows > 1000


async def test_pg_estimate_of_a_table_without_statistics() -> None:
    # Свежую таблицу autovacuum ещё не видел: размер берётся с диска.
    admin = await psycopg.AsyncConnection.connect(
        host=WAREHOUSE_PG_HOST,
        port=WAREHOUSE_PG_PORT,
        dbname=WAREHOUSE_DATABASE,
        user="shop",
        password="shop",
        autocommit=True,
    )
    async with admin:
        await admin.execute("DROP TABLE IF EXISTS shop.fresh")
        await admin.execute(
            "CREATE TABLE shop.fresh WITH (autovacuum_enabled = off) AS "
            "SELECT n AS id, 'paid' AS status FROM generate_series(1, 5000) AS n"
        )
        try:
            await admin.execute("GRANT SELECT ON shop.fresh TO verdict_ro")
            estimate = await pg().estimate(
                "SELECT avg(id) FROM shop.fresh WHERE status = 'no such status'", LIMITS
            )
        finally:
            await admin.execute("DROP TABLE shop.fresh")
    assert estimate.rows is not None
    assert 1000 < estimate.rows < 50_000


async def test_ch_estimate_before_execute() -> None:
    estimate = await ch().estimate(
        "SELECT user_id FROM shop.events WHERE ts > now() - toIntervalDay(7)", LIMITS
    )
    assert estimate.rows is not None
    assert estimate.rows > 0
    assert estimate.details["parts"] >= 1


async def test_ch_estimate_of_metadata_only_query_is_zero() -> None:
    # count() целиком читается из метаданных: сканировать нечего.
    estimate = await ch().estimate("SELECT count() FROM shop.events", LIMITS)
    assert estimate.rows == 0


async def test_ch_execute_returns_rows_within_limit() -> None:
    result = await ch().execute("SELECT count() FROM shop.events", LIMITS)
    assert result.rows[0][0] == 50_000


async def test_ch_result_is_cut_to_the_limit() -> None:
    result = await ch().execute("SELECT event_id FROM shop.events", Limits(max_result_rows=10))
    assert len(result.rows) == 10
    assert result.truncated


async def test_ch_write_is_refused_by_the_database() -> None:
    with pytest.raises(WarehouseError) as error:
        await ch().execute("INSERT INTO shop.events (event_id) VALUES (1)", LIMITS)
    assert error.value.code == "warehouse_query_failed"


# --- выбор адаптера -----------------------------------------------------------------


def test_adapter_is_chosen_by_driver() -> None:
    def credentials(driver: Driver) -> Credentials:
        return Credentials(
            driver=driver, host="h", port=None, database="d", username="u", secret="s"
        )

    assert isinstance(adapter_for(credentials(Driver.POSTGRES)), PostgresAdapter)
    assert isinstance(adapter_for(credentials(Driver.CLICKHOUSE)), ClickHouseAdapter)
    assert isinstance(adapter_for(credentials(Driver.BIGQUERY)), BigQueryAdapter)
