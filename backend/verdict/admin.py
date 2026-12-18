"""Команды администратора Verdict: `verdict company …` (ТЗ 4, S1, «Заведение компании»).

Экрана админки в MVP нет: компании и владельцев основатель заводит отсюда.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.config import get_settings
from verdict.core.db import make_engine, make_sessionmaker
from verdict.core.errors import AppError, translate
from verdict.modules.auth import service as auth
from verdict.modules.llm.errors import LLMError
from verdict.modules.notify import service as notify
from verdict.modules.notify.models import Notification
from verdict.modules.org import service as org
from verdict.modules.org.models import CompanyStatus, Locale
from verdict.worker import app as queue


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
) -> tuple[str, Notification]:
    """Компания, владелец и письмо-приглашение ему.

    Задачу на отправку ставит `run_create`, уже после commit: до него воркер не
    увидел бы ни приглашения, ни письма.
    """
    async with sessions() as session, session.begin():
        created = await org.create_company(
            session, name=name, owner_email=owner_email, owner_name=owner_name, locale=locale
        )
        token = await auth.create_invite(session, created.owner, created_by=None)
        notification = await notify.queue_invite(
            session, user=created.owner, company=created.company, email_token_id=token.id
        )
    report = (
        f"company {created.company.name} ({created.company.id})\n"
        f"owner {created.owner.email} ({created.owner.id}), status {created.owner.status}\n"
        f"invite email queued ({notification.id})"
    )
    return report, notification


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
    async def action(sessions: async_sessionmaker[AsyncSession]) -> str:
        report, notification = await create_company(
            sessions, name=name, owner_email=owner_email, owner_name=owner_name, locale=locale
        )
        # Очередь открывается только здесь: команда администратора — короткий
        # процесс, а не сервис с пулом соединений.
        async with queue.open_async():
            await notify.deliver_later(notification)
        return report

    return await _report(action)


async def run_set_status(*, name: str, status: CompanyStatus) -> int:
    return await _report(lambda sessions: set_company_status(sessions, name=name, status=status))


async def check_llm() -> int:
    """`verdict llm check` — кнопка «Проверить модель» до экранов (tech-spec 5.4).

    Настройки провайдера живут в окружении, поэтому первый живой прогон по
    ключу основателя делается отсюда, а не из браузера: UI настроек придёт
    вместе с мастером первого запуска.
    """
    from verdict.modules.llm import service as llm
    from verdict.modules.llm.provider import get_provider

    settings = get_settings()
    async with _sessions() as sessions:
        try:
            provider = get_provider(settings)
        except LLMError as exc:
            print(f"provider is not configured: {exc.code} ({exc.detail})")
            return 1
        result = await llm.check_model(provider, sessions)

    print(f"provider {result.provider}, model {result.model}")
    if not result.ok:
        print(f"call failed: {result.error_code} ({result.detail})")
        return 1
    price = "unknown" if result.cost_usd is None else f"${result.cost_usd:.6f}"
    print(
        f"tools supported: {'yes' if result.tools_supported else 'no'}\n"
        f"tokens in/out: {result.input_tokens}/{result.output_tokens}, cost estimate {price}\n"
        f"took {result.duration_ms} ms"
    )
    # Модель без инструментов дизайн вести не может — это отказ, а не замечание.
    return 0 if result.tools_supported else 2


async def run_eval(*, directory: Path | None, as_json: bool) -> int:
    """`verdict eval` — сценарии дизайна на живой модели (tech-spec 5.5).

    Фиктивный провайдер здесь бессмыслен: записанные ответы проверяет pytest, а
    эта команда отвечает на другой вопрос — ведёт ли себя настоящая модель так
    же, как запись. Поэтому на `LLM_PROVIDER=fake` она отказывается работать.
    """
    from verdict.modules.assistant import eval as design_eval

    settings = get_settings()
    if settings.llm_provider == "fake":
        print("error: eval needs a real provider; set LLM_PROVIDER and LLM_MODEL")
        return 2

    scenarios = design_eval.load(directory or design_eval.SCENARIOS)
    if not scenarios:
        print("error: no scenarios found")
        return 2

    company_name = f"Verdict eval {uuid.uuid4().hex[:8]}"
    results: list[design_eval.Outcome] = []
    async with _sessions() as sessions:
        company_id, owner, metric_id, team_id = await design_eval.prepare(
            sessions, name=company_name
        )
        try:
            for scenario in scenarios:
                results.append(
                    await design_eval.run_scenario(
                        sessions,
                        scenario=scenario,
                        settings=settings,
                        company_id=company_id,
                        author=owner,
                        metric_id=metric_id,
                        team_id=team_id,
                    )
                )
        finally:
            await design_eval.close(sessions, name=company_name)

    print(design_eval.report(results, as_json=as_json))
    return 1 if design_eval.summary(results)["failed"] else 0
