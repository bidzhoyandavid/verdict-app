"""Эталонные диалоги анализа: записанные ответы модели (tech-spec 5.5).

На анализе ассистент только переводит слова человека в отклонения из
закрытого списка. Здесь держатся границы, которые обеспечивает код, а не
промпт: отклонение записывается, но не запускается; тип вне списка
отклоняет сервис; план после одобрения модели недоступен — инструмента нет.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_4.test_golden_dialogs import replay
from tests.stage_5.test_review_api import Crew
from tests.stage_6.test_launch import load
from tests.stage_7.conftest import longer
from verdict.config import Settings
from verdict.modules.analysis import service
from verdict.modules.analysis.models import AnalysisRun, AnalysisSource, AnalysisStatus
from verdict.modules.assistant import loop
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.provider import get_provider
from verdict.modules.tests import service as tests

pytestmark = pytest.mark.stage_7

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "analysis"


async def _draft(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    run = await service.start(
        db,
        settings=settings,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        source=AnalysisSource.WAREHOUSE,
    )
    await db.commit()
    return run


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
        # Идентификаторы компании, теста и людей в запрос к модели не уходят.
        forbidden=[
            str(scene.company_id),
            str(scene.test_id),
            str(scene.product_id),
            str(scene.first_id),
        ],
    )
    return result


async def _run(db: AsyncSession, crew: Crew, run_id: uuid.UUID) -> AnalysisRun:
    db.expire_all()
    return await service.get_run(
        db, company_id=crew.scene.company_id, test_id=crew.scene.test_id, run_id=run_id
    )


async def test_words_become_a_window_that_waits_for_the_signer(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    # Окну нужен период длиннее двух дней: демо-тест остановлен в день запуска.
    await longer(db, analysable)
    run_id = (await _draft(db, analysable, settings)).id

    result = await _talk(
        db,
        sessions,
        analysable,
        settings,
        scenario="window_from_words",
        says="Первые два дня шла акция, их не считай",
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["set_analysis_deviations"]
    run = await _run(db, analysable, run_id)
    # Записано, но не запущено: запуск — человек, подтверждение — подписавший.
    assert run.status == AnalysisStatus.DRAFT
    [window] = run.deviations
    assert window["type"] == "window"
    assert window["drop_first_days"] == 2
    assert window["instruction"] == "Первые два дня шла акция, их не считай"
    assert window["impact"]["kind"] == "window"


async def test_a_method_change_is_refused_by_code(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    run_id = (await _draft(db, analysable, settings)).id

    result = await _talk(
        db,
        sessions,
        analysable,
        settings,
        scenario="refuses_a_method_change",
        says="Посчитай Манна — Уитни, так надёжнее",
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert "нельзя" in result.text
    assert (await _run(db, analysable, run_id)).deviations == []
    messages = await tests.list_messages(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert any('"refused": "deviation_invalid"' in message.text for message in messages)


async def test_the_frozen_plan_has_no_tool_in_analysis(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    await _draft(db, analysable, settings)
    before = dict((await service.plan_in_force(db, test=await load(db, analysable.scene))).plan)

    result = await _talk(
        db,
        sessions,
        analysable,
        settings,
        scenario="cannot_edit_the_plan",
        says="Поставь ожидаемый эффект 2 %",
    )

    assert result.outcome is loop.Outcome.ANSWERED
    messages = await tests.list_messages(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert any("There is no tool named update_plan_field" in message.text for message in messages)
    db.expire_all()
    after = (await service.plan_in_force(db, test=await load(db, analysable.scene))).plan
    assert after == before


def test_a_recording_folder_gives_each_stage_its_own_dialog(tmp_path: Path) -> None:
    """Сквозной прогон: в анализе модель отвечает по записи анализа, а не дизайна."""
    recording = (GOLDEN / "window_from_words.json").read_text(encoding="utf-8")
    (tmp_path / "analysis.json").write_text(recording, encoding="utf-8")
    settings = Settings(llm_provider="fake", llm_recording=str(tmp_path))

    provider = get_provider(settings, scenario="analysis")

    assert isinstance(provider, FakeProvider)
    assert provider.remaining == 2
