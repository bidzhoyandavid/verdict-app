"""Общие фикстуры. Тесты идут на настоящем PostgreSQL (tech-spec 15.1, уровень 4).

Окружение задаётся до импорта verdict: настройки кешируются при первом чтении.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://verdict:verdict@localhost:5433/verdict_test"
)
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DATABASE_URL,
        # Пустые значения перекрывают .env разработчика: тесты не ходят наружу.
        "SENTRY_DSN": "",
        "LLM_PROVIDER": "fake",
        "LLM_API_KEY": "",
        "LOG_FORMAT": "json",
    }
)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from verdict.config import Settings, get_settings  # noqa: E402
from verdict.core.ids import new_id  # noqa: E402
from verdict.main import create_app  # noqa: E402
from verdict.modules.org import service as org  # noqa: E402
from verdict.modules.org.service import NewCompany  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    # Асинхронный psycopg не работает на Proactor-цикле, который на Windows
    # по умолчанию. На Linux Selector-цикл и есть цикл по умолчанию. None вернуть
    # нельзя: pytest-asyncio требует непустой словарь и падает на сборе тестов.
    return {"selector": asyncio.SelectorEventLoop}


STAGE_MARKERS = tuple(f"stage_{n}" for n in range(11))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # verify --up-to N отбирает тесты по метке этапа: тест без метки молча
    # выпал бы из контрольного набора. Поэтому без метки — ошибка сбора.
    unmarked = [
        item.nodeid
        for item in items
        if not any(item.get_closest_marker(marker) for marker in STAGE_MARKERS)
    ]
    if unmarked:
        raise pytest.UsageError(
            "tests without a stage marker (pytestmark = pytest.mark.stage_N):\n  "
            + "\n  ".join(unmarked)
        )


def _admin_conninfo(url: str) -> tuple[str, str]:
    """Адрес служебной базы postgres на том же сервере и имя тестовой базы."""
    base, name = url.rsplit("/", 1)
    return f"{base}/postgres", name


def recreate_database(url: str) -> None:
    admin, name = _admin_conninfo(url)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def drop_database(url: str) -> None:
    admin, name = _admin_conninfo(url)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = url.replace("postgresql://", "postgresql+psycopg://", 1)
    # Логгер alembic перенастроил бы корневой логгер посреди прогона.
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


@pytest.fixture(scope="session")
def migrated_db(settings: Settings) -> Iterator[str]:
    """Чистая тестовая база с применёнными миграциями — одна на прогон."""
    recreate_database(settings.conninfo)
    command.upgrade(alembic_config(settings.conninfo), "head")
    yield settings.conninfo
    drop_database(settings.conninfo)


@pytest.fixture(scope="session")
async def engine(migrated_db: str, settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.sqlalchemy_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Сессия в транзакции, которая откатывается после теста.

    commit внутри теста фиксирует только savepoint — тесты не видят данных друг друга.
    """
    async with engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield session
        finally:
            await session.close()
            await trans.rollback()


@pytest.fixture(scope="session")
async def app(migrated_db: str, settings: Settings) -> AsyncIterator[Any]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: Any) -> AsyncIterator[AsyncClient]:
    # raise_app_exceptions=False: проверяем ответ 500, а не проброс исключения.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


MakeCompany = Callable[..., Awaitable[NewCompany]]


@pytest.fixture
def make_company(db: AsyncSession) -> MakeCompany:
    """Компания с владельцем (приглашён) в тестовой транзакции. Имена и почты уникальны."""

    async def factory(name: str | None = None, owner_email: str | None = None) -> NewCompany:
        suffix = new_id().hex[-12:]
        created = await org.create_company(
            db,
            name=name or f"Company {suffix}",
            owner_email=owner_email or f"owner-{suffix}@example.com",
            owner_name="Owner",
        )
        await db.commit()
        return created

    return factory


@pytest.fixture
def sessions(db: AsyncSession) -> async_sessionmaker[AsyncSession]:
    """Фабрика сессий для кода, который сам открывает транзакции (журнал модели, CLI).

    Сессии — на соединении тестовой транзакции: их commit фиксирует только
    savepoint, а откат после теста убирает всё.
    """
    return async_sessionmaker(
        bind=cast(AsyncConnection, db.bind),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
