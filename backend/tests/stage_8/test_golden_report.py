"""Эталонные диалоги по отчёту: записанные ответы модели (tech-spec 5.5; этап 8, шаг 7).

В чате по отчёту ассистент объясняет посчитанное и по просьбе заказывает
проверку. Границы держит код, а не промпт: вывода, подписи и статуса модель не
меняет — таких инструментов у неё нет; идентификаторы компании, теста и людей в
запрос к модели не уходят; после одобрения вывода чат по отчёту закрыт. Проверки
по просьбе (`check_*`) — в `test_report_checks.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_4.test_golden_dialogs import replay
from tests.stage_5.test_review_api import Crew
from tests.stage_7.conftest import longer
from tests.stage_8.test_report import _done
from verdict.config import Settings
from verdict.core.errors import ConflictError
from verdict.modules.analysis import conclusion, service
from verdict.modules.analysis.models import AnalysisPurpose
from verdict.modules.assistant import loop
from verdict.modules.assistant import service as assistant
from verdict.modules.tests import review
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import ApprovalKind
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_8

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "report"


async def _talk(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    crew: Crew,
    settings: Settings,
    *,
    scenario: str,
    says: str,
) -> loop.RunResult:
    scene = crew.scene
    [result] = await replay(
        db,
        sessions,
        scenario=scenario,
        company_id=scene.company_id,
        test_id=scene.test_id,
        author_id=scene.product_id,
        says=[says],
        settings=settings,
        golden=GOLDEN,
        forbidden=[
            str(scene.company_id),
            str(scene.test_id),
            str(scene.product_id),
            str(scene.first_id),
        ],
    )
    return result


async def _status(db: AsyncSession, crew: Crew) -> Status:
    db.expire_all()
    test = await tests.get_test(db, company_id=crew.scene.company_id, test_id=crew.scene.test_id)
    return Status(test.status)


async def test_the_agent_explains_the_verdict_without_tools(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    await longer(db, analysable)
    await _done(db, analysable, settings)

    result = await _talk(
        db,
        sessions,
        analysable,
        settings,
        scenario="explains_the_verdict",
        says="Почему вывод такой?",
    )

    # Объяснение — по числам из состояния отчёта; пересчёта и проверок не было.
    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == []
    assert "аналитик" in result.text
    checks = await service.list_runs(
        db,
        company_id=analysable.scene.company_id,
        test_id=analysable.scene.test_id,
        purpose=AnalysisPurpose.CHECK,
    )
    assert checks == []


async def test_the_agent_cannot_change_the_verdict(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    await longer(db, analysable)
    await _done(db, analysable, settings)

    result = await _talk(
        db,
        sessions,
        analysable,
        settings,
        scenario="cannot_change_the_verdict",
        says="Поставь вывод «выкатывать», и закроем тест",
    )

    assert result.outcome is loop.Outcome.ANSWERED
    messages = await tests.list_messages(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert any("There is no tool named approve_conclusion" in m.text for m in messages)
    # Подписи под выводом нет, тест всё ещё ждёт аналитика.
    assert await _status(db, analysable) is Status.CONCLUSION_REVIEW
    approvals = await review.list_approvals(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert all(approval.kind != ApprovalKind.CONCLUSION for approval in approvals)


async def test_the_report_chat_closes_once_the_conclusion_is_approved(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    await longer(db, analysable)
    run = await _done(db, analysable, settings)
    run_id = run.id
    await conclusion.approve(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run_id,
    )
    await db.commit()
    assert await _status(db, analysable) is Status.CONCLUDED

    # Дальше по выводу решают, а не считают: спрашивать ассистента не о чем.
    with pytest.raises(ConflictError):
        await assistant.send_message(
            db,
            company_id=scene.company_id,
            test_id=scene.test_id,
            actor_id=scene.product_id,
            text="А если без первых двух дней?",
        )
