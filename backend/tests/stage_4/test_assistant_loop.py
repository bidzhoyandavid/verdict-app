"""Цикл агента: шаг, вопрос человеку, лимиты, отказы инструментов (T3, T10).

Модели здесь нет: фиктивный провайдер отдаёт записанные ответы, инструменты —
заглушки. Проверяется поведение цикла, а не качество модели (это эталонные
диалоги, шаг 9).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany
from tests.stage_4.test_tests_model import full_draft
from verdict.config import Settings
from verdict.core.errors import ConflictError, ForbiddenError
from verdict.modules.assistant import conversation, loop, prompt
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.tools import ASK_USER, Tool, ToolBox, ToolCallContext
from verdict.modules.llm.errors import LLMError, LLMErrorCode
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.schemas import (
    LLMResponse,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Usage,
)
from verdict.modules.llm.service import LLMClient
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import MessageRole
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_4

SCHEMA_TOOL = ToolSpec(
    name="get_schema",
    description="Схема таблиц",
    input_schema={"type": "object", "properties": {"table": {"type": "string"}}},
)


def answer(text: str, **usage: int) -> LLMResponse:
    return LLMResponse(
        model="fake-model",
        content=[TextBlock(text=text)],
        usage=Usage(**usage) if usage else Usage(input_tokens=100, output_tokens=20),
    )


def calls(*blocks: ToolUseBlock, text: str = "", **usage: int) -> LLMResponse:
    content: list[Any] = [TextBlock(text=text)] if text else []
    content.extend(blocks)
    return LLMResponse(
        model="fake-model",
        content=content,
        stop_reason="tool_use",
        usage=Usage(**usage) if usage else Usage(input_tokens=100, output_tokens=20),
    )


def use(name: str, call_id: str = "call_1", **arguments: Any) -> ToolUseBlock:
    return ToolUseBlock(id=call_id, name=name, input=arguments)


def schema_tool(answers: list[str] | None = None, fail: Exception | None = None) -> ToolBox:
    """Набор из одного инструмента: он отвечает текстом или падает."""
    replies = list(answers or ["shop.orders: user_id uuid, amount numeric"])

    async def handler(
        session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
    ) -> str:
        if fail is not None:
            raise fail
        return replies.pop(0) if replies else "no more"

    return ToolBox([Tool(spec=SCHEMA_TOOL, handler=handler)])


async def make_design_test(
    db: AsyncSession, make_company: MakeCompany
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Тест в дизайне: компания, тест, автор."""
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    await db.commit()
    return created.company.id, test.id, created.owner.id


def settings_for(*, max_steps: int = 12, max_tokens: int = 400_000) -> Settings:
    return Settings(
        secret_key="test secret",
        encryption_keys="dmVyZGljdC10ZXN0LWVuY3J5cHRpb24ta2V5LTAwMDE=",
        llm_max_steps=max_steps,
        llm_max_tokens_per_test=max_tokens,
    )


async def run_step(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    actor_id: uuid.UUID,
    steps: list[Any],
    toolbox: ToolBox | None = None,
    limits: Settings | None = None,
) -> loop.RunResult:
    provider = FakeProvider(steps, model="fake-model")
    return await assistant.advance(
        db,
        sessions,
        request=assistant.StepRequest(
            company_id=company_id, test_id=test_id, actor_id=actor_id, locale="ru"
        ),
        settings=limits or settings_for(),
        client=LLMClient(provider, sessions),
        toolbox=toolbox if toolbox is not None else ToolBox(),
    )


async def test_tool_result_goes_back_to_the_model_and_the_answer_lands_in_the_chat(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)
    await assistant.send_message(
        db,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        text="Помоги с дизайном",
    )

    result = await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[
            calls(use("get_schema", table="shop.orders"), text="Смотрю схему"),
            answer("Базовую конверсию возьмём из shop.orders."),
        ],
        toolbox=schema_tool(),
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.steps == 2
    assert result.tool_calls == ["get_schema"]

    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert [MessageRole(message.role) for message in messages] == [
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL,
        MessageRole.ASSISTANT,
    ]
    assert messages[2].context["name"] == "get_schema"
    assert messages[2].context["is_error"] is False
    assert messages[-1].text.startswith("Базовую конверсию")


async def test_ask_user_stops_the_loop_and_the_answer_resumes_it(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """HITL: вопрос останавливает цикл, состояние лежит в переписке."""
    company_id, test_id, author_id = await make_design_test(db, make_company)
    await assistant.send_message(
        db, company_id=company_id, test_id=test_id, actor_id=author_id, text="Начнём"
    )

    asked = await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[
            calls(
                use(
                    ASK_USER,
                    "ask_1",
                    question="По кому считаем — по пользователям?",
                    field="randomization_unit",
                ),
                text="Уточню одно",
            )
        ],
    )

    assert asked.outcome is loop.Outcome.QUESTION
    assert asked.question_field == "randomization_unit"
    # Сказанное перед вопросом человек видит вместе с ним, одним сообщением.
    assert asked.text == "Уточню одно\n\nПо кому считаем — по пользователям?"

    # Ответ человека ссылается на тот самый вызов ask_user.
    await assistant.send_message(
        db, company_id=company_id, test_id=test_id, actor_id=author_id, text="По пользователям"
    )
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["tool_use_id"] == "ask_1"

    provider = FakeProvider([answer("Хорошо, единица — пользователь.")], model="fake-model")
    resumed = await assistant.advance(
        db,
        sessions,
        request=assistant.StepRequest(
            company_id=company_id, test_id=test_id, actor_id=author_id, locale="ru"
        ),
        settings=settings_for(),
        client=LLMClient(provider, sessions),
        toolbox=ToolBox(),
    )

    assert resumed.outcome is loop.Outcome.ANSWERED
    # Модель получила ответ человека результатом инструмента: без этого
    # провайдер не принял бы запрос вовсе.
    [request] = provider.requests
    results = [
        block
        for message in request.messages
        for block in message.content
        if isinstance(block, ToolResultBlock) and block.tool_use_id == "ask_1"
    ]
    assert [block.content for block in results] == ["По пользователям"]


async def test_the_step_limit_stops_a_model_that_only_calls_tools(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    result = await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[
            calls(use("get_schema", f"call_{number}", table="shop.orders")) for number in range(3)
        ],
        toolbox=schema_tool(answers=["a", "b", "c"]),
        limits=settings_for(max_steps=3),
    )

    assert result.outcome is loop.Outcome.STEP_LIMIT
    assert result.steps == 3
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["reason"] == "step_limit"
    assert "шагов" in messages[-1].text


async def test_the_token_limit_is_checked_before_the_model_is_called(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Лимит токенов на тест: узнать о нём после вызова — значит уже заплатить."""
    company_id, test_id, author_id = await make_design_test(db, make_company)
    # Первый шаг укладывается в лимит и тратит его почти целиком.
    await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[answer("первый", input_tokens=900, output_tokens=200)],
        limits=settings_for(max_tokens=1000),
    )

    refused = FakeProvider([], model="fake-model")
    result = await assistant.advance(
        db,
        sessions,
        request=assistant.StepRequest(company_id=company_id, test_id=test_id, actor_id=author_id),
        settings=settings_for(max_tokens=1000),
        client=LLMClient(refused, sessions),
        toolbox=ToolBox(),
    )

    assert result.outcome is loop.Outcome.TOKEN_LIMIT
    # Модель не вызывалась вовсе: записанных ответов у провайдера нет.
    assert refused.requests == []
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["reason"] == "token_limit"


async def test_an_unknown_tool_comes_back_as_an_error_the_model_can_fix(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    result = await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[calls(use("drop_everything", table="shop.orders")), answer("Понял, так нельзя.")],
        toolbox=schema_tool(),
    )

    assert result.outcome is loop.Outcome.ANSWERED
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    failed = [message for message in messages if message.context.get("is_error")]
    assert len(failed) == 1
    assert "no tool named drop_everything" in failed[0].text


async def test_a_failing_tool_does_not_break_the_step(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    result = await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[calls(use("get_schema", table="shop.secret")), answer("Возьму другую таблицу.")],
        toolbox=schema_tool(fail=ConflictError("table_not_visible")),
    )

    assert result.outcome is loop.Outcome.ANSWERED
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    [failed] = [message for message in messages if MessageRole(message.role) is MessageRole.TOOL]
    assert "table_not_visible" in failed.text
    assert failed.context["is_error"] is True


async def test_a_model_refusal_is_written_into_the_chat(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    result = await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[LLMError(LLMErrorCode.OVERLOADED, "529")],
    )

    assert result.outcome is loop.Outcome.FAILED
    assert result.error_code == "llm_overloaded"
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["code"] == "llm_overloaded"
    assert messages[-1].text


async def test_the_assistant_is_silent_while_the_test_runs(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    test.status = Status.RUNNING
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await assistant.send_message(
            db,
            company_id=created.company.id,
            test_id=test.id,
            actor_id=created.owner.id,
            text="Привет",
        )

    assert failure.value.code == "assistant_not_in_design"


async def test_only_the_author_writes_to_the_assistant(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    company_id, test_id, _ = await make_design_test(db, make_company)

    with pytest.raises(ForbiddenError):
        await assistant.send_message(
            db, company_id=company_id, test_id=test_id, actor_id=uuid.uuid4(), text="Чужой тест"
        )


async def test_the_prompt_carries_the_rules_and_what_is_still_missing(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    company_id, test_id, _ = await make_design_test(db, make_company)
    test = await tests.get_test(db, company_id=company_id, test_id=test_id)

    system = await assistant.build_prompt(db, test=test, locale="ru")

    assert "ask_user" in system
    assert "compute_power" in system
    assert "expected_effect" in system
    # Язык ответа — языком человека, а не промпта.
    assert "(ru)" in system


def test_the_conversation_groups_tool_results_into_one_message() -> None:
    """Протокол инструментов: результаты всех вызовов — первым же сообщением."""

    class Row:
        def __init__(self, role: str, text: str, context: dict[str, Any]) -> None:
            self.role = role
            self.text = text
            self.context = context

    rows = [
        Row("user", "Начнём", {}),
        Row(
            "assistant",
            "Смотрю",
            {
                "tool_calls": [
                    {"id": "c1", "name": "get_schema", "input": {}},
                    {"id": "ask_1", "name": ASK_USER, "input": {}},
                ]
            },
        ),
        Row("tool", "shop.orders: ...", {"tool_use_id": "c1", "name": "get_schema"}),
        Row("assistant", "Вопрос?", {"kind": "question", "tool_use_id": "ask_1"}),
        Row("user", "По пользователям", {"tool_use_id": "ask_1"}),
    ]

    messages = conversation.to_llm(rows)  # type: ignore[arg-type]

    assert [message.role for message in messages] == ["user", "assistant", "user"]
    assert len(messages[1].content) == 3
    # Оба результата в одном сообщении: ответ инструмента и ответ человека.
    assert [getattr(block, "tool_use_id", "") for block in messages[2].content] == ["c1", "ask_1"]


def test_the_prompt_builder_keeps_the_plan_readable() -> None:
    system = prompt.build(locale="en", plan={"variants": 2}, test={"name": "Pay button"})

    assert '"variants": 2' in system
    assert "Pay button" in system


async def test_the_worker_task_runs_the_step(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    make_company: MakeCompany,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """К модели ходит воркер: задача `assistant.step` крутит тот же цикл."""
    from verdict.modules.assistant import tasks
    from verdict.worker import use_sessions

    company_id, test_id, author_id = await make_design_test(db, make_company)
    await assistant.send_message(
        db, company_id=company_id, test_id=test_id, actor_id=author_id, text="Начнём"
    )
    await db.commit()

    provider = FakeProvider([answer("Готов помочь с планом.")], model="fake-model")
    # Провайдера служба берёт из настроек; в тесте подменяется он, а не ключ.
    monkeypatch.setattr(assistant, "get_provider", lambda settings, **_: provider)
    use_sessions(sessions)
    try:
        outcome = await tasks.step(
            company_id=str(company_id), test_id=str(test_id), actor_id=str(author_id)
        )
    finally:
        use_sessions(None)

    assert outcome == "answered"
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].text == "Готов помочь с планом."


async def test_every_model_call_of_the_step_lands_in_the_journal(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Журнал вызовов (tech-spec 5.1): по нему же считается лимит на тест."""
    from verdict.modules.llm import service as llm

    company_id, test_id, author_id = await make_design_test(db, make_company)

    await run_step(
        db,
        sessions,
        company_id=company_id,
        test_id=test_id,
        actor_id=author_id,
        steps=[
            calls(use("get_schema", table="shop.orders"), input_tokens=1000, output_tokens=100),
            answer("Готово.", input_tokens=1200, output_tokens=80),
        ],
        toolbox=schema_tool(),
    )

    journal = await llm.recent_calls(db, company_id=company_id)
    assert [call.purpose for call in journal] == ["design", "design"]
    assert {call.test_id for call in journal} == {test_id}
    assert await llm.tokens_used(db, company_id=company_id, test_id=test_id) == 2380
