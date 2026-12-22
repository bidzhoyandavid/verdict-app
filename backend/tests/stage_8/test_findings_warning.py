"""Агент предупреждает о расхождениях данных с планом (этап 8, шаг 1).

Находит код: конвейер останавливает прогон вопросом. Предупреждает агент: в
переписку ложится событие с фактами, и шаг агента объясняет человеку, что
найдено и что проверить. Считать модель ничего не считает, а отвечать на
вопрос конвейера — решение человека.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_5.test_review_api import Crew
from verdict.config import Settings
from verdict.modules.analysis import service
from verdict.modules.analysis.models import AnalysisRun, AnalysisSource, AnalysisStatus
from verdict.modules.assistant import conversation, loop
from verdict.modules.assistant import service as assistant
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.provider import get_provider
from verdict.modules.llm.service import LLMClient
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import Message, MessageRole

pytestmark = pytest.mark.stage_8

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "findings"
SHARE = 0.9836


async def _waiting(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    """Прогон, который конвейер остановил вопросом «много пустых значений».

    Вопрос ставится руками: здесь проверяется агент, а не сам конвейер — его
    проверки держат тесты этапа 7.
    """
    run = await service.start(
        db,
        settings=settings,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        source=AnalysisSource.WAREHOUSE,
    )
    metric_id = run.queries[0]["metric_id"]
    run.status = AnalysisStatus.WAITING_ANSWER
    run.questions = [
        {
            "id": f"nulls_high:{metric_id}",
            "code": "nulls_high",
            "facts": {"metric_id": metric_id, "share": SHARE},
            "options": ["continue", "stop"],
            "answer": None,
        }
    ]
    await db.commit()
    return run


async def test_a_data_question_makes_the_agent_warn_the_user(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    scene = analysable.scene
    run = await _waiting(db, analysable, settings)

    step = await assistant.analysis_findings(db, run=run)
    await db.commit()
    assert step is not None
    assert step.test_id == scene.test_id

    provider = FakeProvider.from_file(
        GOLDEN / "warns_about_empty_values.json",
        model="golden-model",
        forbidden=[str(scene.company_id), str(scene.test_id), str(scene.product_id)],
    )
    result = await assistant.advance(
        db,
        sessions,
        request=step,
        settings=settings,
        client=LLMClient(provider, sessions),
    )
    await db.commit()

    assert result.outcome is loop.Outcome.ANSWERED
    assert provider.remaining == 0
    [request] = provider.requests
    # Модель видит то, что нашёл код, и имя метрики — объяснять есть чем.
    assert "nulls_high" in request.system
    assert str(SHARE) in request.system
    assert "Конверсия" in request.system
    assert "Data questions" in request.system
    assert "[Verdict event]" in request.messages[-1].content[-1].text  # type: ignore[union-attr]

    messages = await tests.list_messages(db, company_id=scene.company_id, test_id=scene.test_id)
    event, answer = messages[-2:]
    assert MessageRole(event.role) is MessageRole.EVENT
    assert event.author_id is None
    assert MessageRole(answer.role) is MessageRole.ASSISTANT
    assert "98 %" in answer.text
    # Решает человек: агент не отвечает на вопрос и не трогает прогон.
    run = await service.get_run(
        db, company_id=scene.company_id, test_id=scene.test_id, run_id=run.id
    )
    assert run.status == AnalysisStatus.WAITING_ANSWER
    assert run.questions[0]["answer"] is None


async def test_without_questions_the_agent_stays_silent(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await service.start(
        db,
        settings=settings,
        company_id=analysable.scene.company_id,
        actor_id=analysable.scene.product_id,
        test_id=analysable.scene.test_id,
        source=AnalysisSource.WAREHOUSE,
    )
    await db.commit()

    assert await assistant.analysis_findings(db, run=run) is None
    messages = await tests.list_messages(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert messages == []


def test_an_event_right_after_an_unanswered_message_joins_it() -> None:
    """Две реплики «человека» подряд — одна: так требует протокол модели."""

    def message(text: str, role: MessageRole) -> Message:
        return Message(id=uuid.uuid4(), role=role, text=text, context={})

    [joined] = conversation.to_llm(
        [
            message("Обрежь выбросы", MessageRole.USER),
            message("[Verdict event] ...", MessageRole.EVENT),
        ]
    )

    assert joined.role == "user"
    assert [block.text for block in joined.content] == [  # type: ignore[union-attr]
        "Обрежь выбросы",
        "[Verdict event] ...",
    ]


def test_after_an_event_the_recorded_model_switches_to_findings(tmp_path: Path) -> None:
    """Сквозной прогон: на событие отвечает запись предупреждения, а не инструкций."""
    recording = (GOLDEN / "warns_about_empty_values.json").read_text(encoding="utf-8")
    (tmp_path / "findings.json").write_text(recording, encoding="utf-8")
    settings = Settings(llm_provider="fake", llm_recording=str(tmp_path))

    provider = get_provider(settings, scenario="findings")

    assert isinstance(provider, FakeProvider)
    assert provider.remaining == 1
    assert json.loads(recording)["steps"]
