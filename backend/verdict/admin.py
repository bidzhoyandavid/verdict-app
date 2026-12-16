"""Команды администратора Verdict: `verdict company …` (ТЗ 4, S1, «Заведение компании»).

Экрана админки в MVP нет: компании и владельцев основатель заводит отсюда.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.config import get_settings
from verdict.core.db import make_engine, make_sessionmaker
from verdict.core.errors import AppError, translate
from verdict.modules.auth import service as auth
from verdict.modules.org import service as org
from verdict.modules.org.models import CompanyStatus, Locale


@asynccontextmanager
async def _sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(get_settings())
    try:
        yield make_sessionmaker(engine)
    finally:
        await engine.dispose()


async def create_company(
    sessions: async_sessionmaker[AsyncSession],
    *,
    name: str,
    owner_email: str,
    owner_name: str,
    locale: Locale,
) -> str:
    async with sessions() as session, session.begin():
        created = await org.create_company(
            session, name=name, owner_email=owner_email, owner_name=owner_name, locale=locale
        )
        # Письмо с этой ссылкой отправит воркер (модуль notify).
        await auth.create_invite(session, created.owner, created_by=None)
    return (
        f"company {created.company.name} ({created.company.id})\n"
        f"owner {created.owner.email} ({created.owner.id}), status {created.owner.status}"
    )


async def set_company_status(
    sessions: async_sessionmaker[AsyncSession], *, name: str, status: CompanyStatus
) -> str:
    async with sessions() as session, session.begin():
        company = await org.set_company_status(session, name=name, status=status)
    return f"company {company.name} ({company.id}): {company.status}"


async def _report(action: Callable[[async_sessionmaker[AsyncSession]], Awaitable[str]]) -> int:
    """Печатает итог; ожидаемая ошибка — код 1 и текст без трассировки."""
    async with _sessions() as sessions:
        try:
            text = await action(sessions)
        except AppError as exc:
            print(f"error: {exc.code}: {translate(exc.code, 'en')}")
            return 1
    print(text)
    return 0


async def run_create(*, name: str, owner_email: str, owner_name: str, locale: Locale) -> int:
    return await _report(
        lambda sessions: create_company(
            sessions, name=name, owner_email=owner_email, owner_name=owner_name, locale=locale
        )
    )


async def run_set_status(*, name: str, status: CompanyStatus) -> int:
    return await _report(lambda sessions: set_company_status(sessions, name=name, status=status))
