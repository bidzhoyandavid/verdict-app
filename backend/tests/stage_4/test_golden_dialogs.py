"""Эталонные диалоги дизайна: записанные ответы модели (tech-spec 5.5).

Здесь проверяется поведение ассистента целиком — от сообщения человека до
того, что он увидел в переписке. Записи лежат в `tests/golden/design`, а
ожидания — тут: это утверждения о нашем коде, и править их должен тот же
человек, который правит код.

Остальной корпус (25–40 сценариев) приходит шагом 9, когда набор инструментов
перестанет меняться; эти пять держат сам цикл.

Контрольный набор этапа: в запросах к модели нет строк данных и
идентификаторов — сторож `forbidden` фиктивного провайдера падает на них сам.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany
from tests.stage_4.test_assistant_loop import (
    make_design_test,
    schema_tool,
    settings_for,
)
from verdict.modules.assistant import loop
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.tools import ToolBox
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.service import LLMClient
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import MessageRole

pytestmark = pytest.mark.stage_4

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "design"


async def replay(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    *,
    scenario: str,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    author_id: uuid.UUID,
    says: list[str],
    toolbox: ToolBox | None = None,
    locale: str = "ru",
    forbidden: list[Any] | None = None,
) -> list[loop.RunResult]:
    """Проиграть сценарий: человек пишет реплики по очереди, цикл отвечает.

    Провайдер один на весь сценарий: записанные ответы кончаются там же, где
    кончается разговор, — лишний вызов модели будет ошибкой, а не заглушкой.
    """
    provider = FakeProvider.from_file(
        GOLDEN / f"{scenario}.json", model="golden-model", forbidden=forbidden or []
    )
    client = LLMClient(provider, sessions)
    results: list[loop.RunResult] = []
    for text in says:
        await assistant.send_message(
            db, company_id=company_id, test_id=test_id, actor_id=author_id, text=text
        )
        results.append(
            await assistant.advance(
                db,
                sessions,
                request=assistant.StepRequest(
                    company_id=company_id,
                    test_id=test_id,
                    actor_id=author_id,
                    locale=locale,
                ),
                settings=settings_for(),
                client=client,
                toolbox=toolbox if toolbox is not None else ToolBox(),
            )
        )
    assert provider.remaining == 0, "сценарий не доигран: остались записанные ответы"
    return results


async def test_the_assistant_asks_about_the_randomization_unit_and_goes_on(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Неясная единица рандомизации — вопрос, а не догадка (T5, раздел 8)."""
    company_id, test_id, author_id = await make_design_test(db, make_company)

    asked, answered = await replay(
        db,
        sessions,
        scenario="asks_randomization_unit",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Помоги с дизайном", "По пользователям"],
    )

    assert asked.outcome is loop.Outcome.QUESTION
    assert asked.question_field == "randomization_unit"
    assert answered.outcome is loop.Outcome.ANSWERED
    assert "пользователь" in answered.text


async def test_the_assistant_reads_the_schema_before_it_answers(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="reads_schema_before_answering",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Какая у нас базовая конверсия?"],
        toolbox=schema_tool(),
        # Значения строк демо-витрины и идентификаторы: ни одно не должно
        # оказаться в запросе к модели (ТЗ 9).
        forbidden=[
            str(test_id),
            str(author_id),
            str(company_id),
            "a3f1c0de-7f1e-4f2b-9a44-0d2b0c8f1e77",
            "customer-91823",
        ],
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["get_schema"]
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert [MessageRole(message.role) for message in messages] == [
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL,
        MessageRole.ASSISTANT,
    ]


async def test_a_closed_table_turns_into_a_question_not_a_guess(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Инструмент отказал — ассистент спрашивает, а не выбирает таблицу наугад."""
    from verdict.core.errors import ForbiddenError

    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="recovers_from_a_tool_error",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Посчитай базовую конверсию"],
        toolbox=schema_tool(fail=ForbiddenError("table_not_visible")),
    )

    assert result.outcome is loop.Outcome.QUESTION
    assert "shop.secret" in result.text
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    [failed] = [message for message in messages if message.context.get("is_error")]
    assert "table_not_visible" in failed.text


async def test_the_assistant_answers_in_the_user_language(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="answers_in_english",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Help me size this test"],
        locale="en",
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert "expected effect" in result.text


async def test_an_overloaded_provider_is_visible_to_the_person(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Отказ провайдера — сообщение в чате: ассистент замолчал не просто так."""
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="provider_is_overloaded",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Начнём"],
    )

    assert result.outcome is loop.Outcome.FAILED
    assert result.error_code == "llm_overloaded"
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["kind"] == "error"
