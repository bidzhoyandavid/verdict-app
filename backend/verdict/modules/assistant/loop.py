"""Цикл агента: сообщение → модель → инструменты → модель → … (tech-spec 5.1).

Один вызов `run` — один шаг разговора: от сообщения человека до ответа,
вопроса или упора в лимит. Шаг выполняется задачей воркера (`tasks.py`): к
модели и к хранилищу клиента ходит только он.

Три остановки, кроме ответа:

- **Вопрос человеку (HITL).** `ask_user` ничего не вычисляет — он прекращает
  разговор. Состояние целиком лежит в переписке теста, поэтому «продолжить»
  после ответа значит просто запустить шаг снова.
- **Лимит шагов** на одно сообщение: модель, зациклившаяся на инструментах,
  тратит деньги и время, и остановить её должен код, а не терпение человека.
- **Лимит токенов на тест:** считается по журналу вызовов, а не по счётчику в
  тесте, и проверяется до вызова — иначе лимит узнаёт о себе постфактум.

Отказ модели — это тоже сообщение в переписке: человек должен видеть, что
ассистент замолчал не просто так.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.modules.assistant import tools as toolkit
from verdict.modules.assistant.tools import ASK_USER, ASK_USER_SPEC, ToolBox, ToolCallContext
from verdict.modules.llm.errors import LLMError
from verdict.modules.llm.schemas import (
    LLMRequest,
    LLMResponse,
    ToolResultBlock,
    ToolUseBlock,
)
from verdict.modules.llm.schemas import Message as LLMMessage
from verdict.modules.llm.service import CallContext, LLMClient, tokens_used
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import MessageRole

log = structlog.get_logger(__name__)

# Длина результата инструмента: схемы и агрегаты короткие, а вот ошибка
# драйвера бывает на килобайты. В модель уходит начало — в журнале всё.
MAX_TOOL_RESULT = 8000


class Outcome(StrEnum):
    ANSWERED = "answered"
    QUESTION = "question"
    STEP_LIMIT = "step_limit"
    TOKEN_LIMIT = "token_limit"  # noqa: S105 — исход шага, не секрет
    FAILED = "failed"


# Тексты остановок: это сообщения в переписке, а не ошибки API, поэтому они
# живут здесь, рядом с местом, где цикл останавливается.
TEXTS: dict[str, dict[str, str]] = {
    "step_limit": {
        "ru": "Остановился: слишком много шагов подряд. Напишите, что уточнить.",
        "en": "Stopped: too many steps in a row. Tell me what to clarify.",
    },
    "token_limit": {
        "ru": "Остановился: исчерпан лимит токенов модели на этот тест.",
        "en": "Stopped: the model token budget for this test is spent.",
    },
}


@dataclass(frozen=True, slots=True)
class Limits:
    max_steps: int
    max_tokens_per_test: int

    @classmethod
    def from_settings(cls, settings: Settings) -> Limits:
        return cls(
            max_steps=settings.llm_max_steps,
            max_tokens_per_test=settings.llm_max_tokens_per_test,
        )


@dataclass(frozen=True, slots=True)
class RunResult:
    """Чем кончился шаг: это решает и фронт (что показать), и API (что вернуть)."""

    outcome: Outcome
    steps: int
    text: str = ""
    question_field: str = ""
    error_code: str = ""
    tool_calls: list[str] = field(default_factory=list)
    tokens: int = 0


async def run(
    session: AsyncSession,
    *,
    client: LLMClient,
    toolbox: ToolBox,
    context: ToolCallContext,
    system: str,
    history: list[LLMMessage],
    limits: Limits,
) -> RunResult:
    """Шаг разговора до ответа, вопроса или лимита.

    `history` — разговор в формате модели (его собирает `conversation.py` из
    переписки теста). Новые сообщения цикл пишет сам: иначе продолжение после
    вопроса пришлось бы собирать из двух источников.
    """
    spent = await tokens_used(session, company_id=context.company_id, test_id=context.test_id)
    if spent >= limits.max_tokens_per_test:
        await _stop(session, context, reason="token_limit", spent=spent)
        return RunResult(outcome=Outcome.TOKEN_LIMIT, steps=0, tokens=spent)

    messages = list(history)
    specs = [*toolbox.specs, ASK_USER_SPEC]
    called: list[str] = []

    for step in range(1, limits.max_steps + 1):
        request = LLMRequest(system=system, messages=messages, tools=specs)
        try:
            response = await client.complete(
                request,
                context=CallContext(
                    purpose="design", company_id=context.company_id, test_id=context.test_id
                ),
            )
        except LLMError as exc:
            await _record_failure(session, context, exc)
            return RunResult(
                outcome=Outcome.FAILED,
                steps=step - 1,
                text=exc.message(context.locale),
                error_code=str(exc.code),
                tool_calls=called,
                tokens=spent,
            )

        spent += response.usage.input_tokens + response.usage.output_tokens
        calls = response.tool_calls
        called.extend(call.name for call in calls)
        await _record_answer(session, context, response)
        messages.append(LLMMessage(role="assistant", content=list(response.content)))

        if not calls:
            return RunResult(
                outcome=Outcome.ANSWERED,
                steps=step,
                text=response.text,
                tool_calls=called,
                tokens=spent,
            )

        question = next((call for call in calls if call.name == ASK_USER), None)
        results = await _run_tools(
            session, context, toolbox, [call for call in calls if call is not question]
        )
        if results:
            messages.append(LLMMessage(role="user", content=results))

        if question is not None:
            # Вопрос записывается последним: сначала в переписке видно, что
            # ассистент успел посмотреть, и только потом — о чём он спросил.
            text = _question_text(response.text, str(question.input.get("question", "")))
            await tests.add_message(
                session,
                company_id=context.company_id,
                test_id=context.test_id,
                role=MessageRole.ASSISTANT,
                text=text,
                context={
                    "kind": "question",
                    "tool_use_id": question.id,
                    "field": question.input.get("field", ""),
                },
            )
            return RunResult(
                outcome=Outcome.QUESTION,
                steps=step,
                text=text,
                question_field=str(question.input.get("field", "")),
                tool_calls=called,
                tokens=spent,
            )

        if spent >= limits.max_tokens_per_test:
            await _stop(session, context, reason="token_limit", spent=spent)
            return RunResult(
                outcome=Outcome.TOKEN_LIMIT, steps=step, tool_calls=called, tokens=spent
            )

    await _stop(session, context, reason="step_limit", spent=spent)
    return RunResult(
        outcome=Outcome.STEP_LIMIT, steps=limits.max_steps, tool_calls=called, tokens=spent
    )


def _question_text(preamble: str, question: str) -> str:
    """Что увидит человек. Экран прячет текст рядом с вызовами инструментов, поэтому
    сказанное перед вопросом переносится в него — но не повтор самого вопроса."""
    preamble, question = preamble.strip(), question.strip()
    if not preamble or preamble.endswith("?") or question in preamble:
        return question or preamble
    return f"{preamble}\n\n{question}"


async def _run_tools(
    session: AsyncSession,
    context: ToolCallContext,
    toolbox: ToolBox,
    calls: list[ToolUseBlock],
) -> list[ToolResultBlock]:
    """Вызовы инструментов по порядку; ошибка инструмента — ответ модели, не падение."""
    results: list[ToolResultBlock] = []
    for call in calls:
        try:
            output = await toolbox.run(session, context, name=call.name, arguments=call.input)
            is_error = False
        except toolkit.UnknownToolError:
            # Модель назвала несуществующий инструмент: пусть попробует снова,
            # это её ошибка, а не отказ системы.
            output = f"There is no tool named {call.name}."
            is_error = True
        except Exception as exc:  # отказ инструмента модель должна увидеть и учесть
            output = _failure_text(exc)
            is_error = True
            log.warning("assistant_tool_failed", tool=call.name, error=type(exc).__name__)

        trimmed = output[:MAX_TOOL_RESULT]
        results.append(ToolResultBlock(tool_use_id=call.id, content=trimmed, is_error=is_error))
        await tests.add_message(
            session,
            company_id=context.company_id,
            test_id=context.test_id,
            role=MessageRole.TOOL,
            text=trimmed,
            context={"tool_use_id": call.id, "name": call.name, "is_error": is_error},
        )
    return results


def _failure_text(exc: Exception) -> str:
    """Что сказать модели об отказе инструмента.

    Код ошибки приложения понятен модели не хуже текста и не тянет наружу
    внутренности: у `AppError` это стабильный ключ.
    """
    code = getattr(exc, "code", None)
    return f"The tool failed: {code}" if code else f"The tool failed: {type(exc).__name__}"


async def _record_answer(
    session: AsyncSession, context: ToolCallContext, response: LLMResponse
) -> None:
    """Ответ модели в переписку: текст и то, что она решила вызвать."""
    await tests.add_message(
        session,
        company_id=context.company_id,
        test_id=context.test_id,
        role=MessageRole.ASSISTANT,
        text=response.text,
        context={
            "model": response.model,
            "stop_reason": response.stop_reason,
            "tool_calls": [
                {"id": call.id, "name": call.name, "input": call.input}
                for call in response.tool_calls
            ],
        },
    )


async def _record_failure(session: AsyncSession, context: ToolCallContext, error: LLMError) -> None:
    await tests.add_message(
        session,
        company_id=context.company_id,
        test_id=context.test_id,
        role=MessageRole.ASSISTANT,
        text=error.message(context.locale),
        context={"kind": "error", "code": str(error.code)},
    )


async def _stop(
    session: AsyncSession, context: ToolCallContext, *, reason: str, spent: int
) -> None:
    texts = TEXTS[reason]
    await tests.add_message(
        session,
        company_id=context.company_id,
        test_id=context.test_id,
        role=MessageRole.ASSISTANT,
        text=texts.get(context.locale, texts["en"]),
        context={"kind": "stopped", "reason": reason, "tokens": spent},
    )
    log.info(
        "assistant_stopped",
        reason=reason,
        test_id=str(context.test_id),
        tokens=spent,
    )
