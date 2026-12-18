"""Общие фикстуры. Тесты идут на настоящем PostgreSQL (tech-spec 15.1, уровень 4).

Окружение задаётся до импорта verdict: настройки кешируются при первом чтении.
"""

from __future__ import annotations

import asyncio
import os
import time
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
        # Письма складываются в память процесса: тесты не ждут SMTP.
        "MAIL_BACKEND": "memory",
        "LLM_API_KEY": "",
        # Модель и адрес тоже из .env не берутся: иначе провайдер в тестах
        # оказывается настроенным по-разному у разных разработчиков.
        "LLM_MODEL": "",
        "LLM_BASE_URL": "",
        # Ключ Fernet для секретов подключений: синтетический, только для тестов.
        "ENCRYPTION_KEYS": "dmVyZGljdC10ZXN0LWVuY3J5cHRpb24ta2V5LTAwMDE=",
        "LOG_FORMAT": "json",
        # http: тестовый клиент не отправляет Secure-cookie, как и браузер по http.
        "PUBLIC_URL": "http://localhost:5180",
    }
)

import httpx  # noqa: E402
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
from verdict.core.db import get_session  # noqa: E402
from verdict.core.ids import new_id  # noqa: E402
from verdict.main import create_app  # noqa: E402
from verdict.modules.auth import repo as auth_repo  # noqa: E402
from verdict.modules.auth.deps import CSRF_COOKIE, CSRF_HEADER  # noqa: E402
from verdict.modules.auth.security import hash_password  # noqa: E402
from verdict.modules.notify.mailer import MemoryMailer, memory_mailer  # noqa: E402
from verdict.modules.org import service as org  # noqa: E402
from verdict.modules.org.models import Locale, Role, User, UserStatus  # noqa: E402
from verdict.modules.org.service import NewCompany  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]

# Витрины клиента из deploy/compose.test.yml (этап 2, шаг 3). В CI — сервисы
# GitHub Actions на своих адресах, поэтому адреса берутся из окружения.
WAREHOUSE_PG_HOST = os.environ.get("TEST_WAREHOUSE_PG_HOST", "localhost")
WAREHOUSE_PG_PORT = int(os.environ.get("TEST_WAREHOUSE_PG_PORT", "5436"))
WAREHOUSE_CH_HOST = os.environ.get("TEST_WAREHOUSE_CH_HOST", "localhost")
WAREHOUSE_CH_PORT = int(os.environ.get("TEST_WAREHOUSE_CH_PORT", "9124"))
WAREHOUSE_DATABASE = "shop"
# Пароль демо-роли: нарочно не равен её имени, иначе проверки «секрет не
# выходит наружу» ловили бы имя пользователя из ответа.
WAREHOUSE_PASSWORD = "demo read only 42"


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


# SQL витрины лежит в репозитории, а не в deploy/ (он в .gitignore): в CI
# смонтировать его некуда, и тот же файл наливает фикстура ниже.
WAREHOUSE_SEEDS = Path(__file__).resolve().parent / "warehouse_demo"


def _seed_postgres_warehouse() -> None:
    """Витрина в PostgreSQL клиента, если её ещё нет.

    В compose её наливает init-скрипт контейнера, а в CI (сервис GitHub Actions
    файлы смонтировать некуда) — этот код. SQL один и тот же.
    """
    dsn = (
        f"host={WAREHOUSE_PG_HOST} port={WAREHOUSE_PG_PORT} "
        f"dbname={WAREHOUSE_DATABASE} user=shop password=shop"
    )
    with psycopg.connect(dsn, autocommit=True) as conn:
        exists = conn.execute("SELECT to_regclass('shop.orders') IS NOT NULL").fetchone()
        if exists and exists[0]:
            return
        conn.execute((WAREHOUSE_SEEDS / "postgres" / "01-schema.sql").read_text(encoding="utf-8"))


def _seed_clickhouse_warehouse() -> None:
    """То же для ClickHouse: ходим по HTTP, чтобы не тянуть клиент в фикстуры."""
    base = f"http://{WAREHOUSE_CH_HOST}:{WAREHOUSE_CH_PORT}/"
    auth = {"user": "shop", "password": "shop"}
    existing = httpx.post(base, params=auth, content="EXISTS TABLE shop.events", timeout=30)
    existing.raise_for_status()
    if existing.text.strip() == "1":
        return
    sql = (WAREHOUSE_SEEDS / "clickhouse" / "01-schema.sql").read_text(encoding="utf-8")
    for statement in (part.strip() for part in sql.split(";")):
        # Комментарии между запросами ClickHouse по HTTP не принимает отдельным телом.
        body = "\n".join(
            line for line in statement.splitlines() if not line.strip().startswith("--")
        ).strip()
        if not body:
            continue
        response = httpx.post(base, params=auth, content=body, timeout=120)
        response.raise_for_status()


def _with_retries(step: Callable[[], None], *, name: str, timeout: float = 90.0) -> None:
    """Витрина может быть ещё не готова.

    Официальный образ ClickHouse поднимает сервер, прогоняет init-скрипты и
    перезапускает его — healthcheck успевает позеленеть до перезапуска, и первый
    же запрос приходит в закрывающийся сервер.
    """
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            step()
            return
        except (OSError, httpx.HTTPError, psycopg.Error) as error:
            last = error
            time.sleep(1.0)
    raise RuntimeError(f"{name}: витрина не поднялась за {timeout:.0f} с") from last


@pytest.fixture(scope="session", autouse=True)
def warehouse_demo() -> None:
    """Витрины клиента для адаптеров (этап 2). Поднимает compose, наливает — этот код."""
    _with_retries(_seed_postgres_warehouse, name="PostgreSQL клиента")
    _with_retries(_seed_clickhouse_warehouse, name="ClickHouse клиента")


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


@pytest.fixture
async def api(app: Any, sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    """Клиент API, который видит данные теста: запросы идут в его транзакции.

    Каждый запрос получает свою сессию, как в проде, но на соединении теста —
    после теста всё откатывается. Cookie клиент хранит между запросами.
    """

    async def test_session() -> AsyncIterator[AsyncSession]:
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_session, None)


def csrf(http: AsyncClient) -> dict[str, str]:
    """Заголовок CSRF, как его ставит фронт: значение из cookie."""
    return {CSRF_HEADER: http.cookies.get(CSRF_COOKIE) or ""}


# Тестовый пароль: подходит под правило S1b и не похож на ключ (gitleaks).
PASSWORD = "plain test words 42"

MakeUser = Callable[..., Awaitable[User]]


@pytest.fixture
def make_user(db: AsyncSession, make_company: MakeCompany) -> MakeUser:
    """Активный пользователь с паролем. Без company_id — владелец новой компании."""

    async def factory(
        *,
        company_id: Any = None,
        role: Role = Role.OWNER,
        password: str = PASSWORD,
        locale: Locale = Locale.RU,
        email: str | None = None,
    ) -> User:
        if company_id is None:
            user = (await make_company(owner_email=email)).owner
        else:
            user = User(
                company_id=company_id,
                email=email or f"user-{new_id().hex[-12:]}@example.com",
                name="Member",
                role=role,
                status=UserStatus.INVITED,
            )
            db.add(user)
            await db.flush()
        org.activate_user(db, user, name=user.name or "Member", locale=locale)
        await auth_repo.set_password_hash(db, user.id, await hash_password(password))
        await db.commit()
        return user

    return factory


@pytest.fixture
def mailer() -> Iterator[MemoryMailer]:
    """Перехватчик писем. Чистится до и после теста: он один на процесс."""
    memory_mailer.clear()
    yield memory_mailer
    memory_mailer.clear()
