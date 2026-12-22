"""Переписка теста → разговор в формате модели (T10, tech-spec 5.1).

Состояние цикла нигде не хранится отдельно: разговор целиком лежит в таблице
`message`, и шаг после вопроса человеку восстанавливается из неё. Поэтому
воркер может упасть, перезапуститься и продолжить с того же места — хранить
«сессию агента» в памяти было бы обещанием, которого очередь не даёт.

Перевод туда и обратно: вызовы инструментов лежат в `context` сообщения
ассистента, результаты — в сообщениях роли `tool`, ответ человека на вопрос —
в сообщении человека со ссылкой на тот самый вызов `ask_user`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from verdict.modules.llm.schemas import (
    ContentBlock,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
)
from verdict.modules.llm.schemas import Message as LLMMessage
from verdict.modules.tests.models import Message, MessageRole


def to_llm(messages: Sequence[Message]) -> list[LLMMessage]:
    """Разговор для модели.

    Результаты инструментов собираются в одно сообщение человека подряд за
    ответом модели: протокол требует, чтобы результаты всех вызовов пришли
    первым же следующим сообщением. Ответ человека на `ask_user` — такой же
    результат, хотя пришёл он часами позже, поэтому он попадает в ту же группу.

    Сообщение-вопрос в переписке — эхо для экрана: сам вызов `ask_user` уже
    лежит в ответе модели, и второй раз он модели не нужен.
    """
    out: list[LLMMessage] = []
    pending: list[ContentBlock] = []

    def flush() -> None:
        if pending:
            out.append(LLMMessage(role="user", content=list(pending)))
            pending.clear()

    for message in messages:
        role = MessageRole(message.role)
        if role is MessageRole.TOOL:
            pending.append(_tool_result(message))
            continue
        if role is MessageRole.USER or role is MessageRole.EVENT:
            tool_use_id = str(message.context.get("tool_use_id", ""))
            if tool_use_id:
                pending.append(ToolResultBlock(tool_use_id=tool_use_id, content=message.text))
                continue
            flush()
            if message.text:
                text = TextBlock(text=message.text)
                # Событие конвейера может прийти сразу за репликой человека, на
                # которую модель ещё не ответила: две реплики подряд — одна.
                if out and out[-1].role == "user":
                    out[-1] = LLMMessage(role="user", content=[*out[-1].content, text])
                else:
                    out.append(LLMMessage(role="user", content=[text]))
            continue
        if message.context.get("kind") == "question":
            continue
        flush()
        block = _assistant(message)
        if block is not None:
            out.append(block)

    flush()
    return out


def _tool_result(message: Message) -> ToolResultBlock:
    return ToolResultBlock(
        tool_use_id=str(message.context.get("tool_use_id", "")),
        content=message.text,
        is_error=bool(message.context.get("is_error", False)),
    )


def pending_question(messages: Sequence[Message]) -> Message | None:
    """Вопрос, на который ещё не ответили: по нему ответ человека станет результатом.

    Ищется с конца: вопрос считается закрытым, как только после него появилось
    сообщение человека.
    """
    for message in reversed(messages):
        if MessageRole(message.role) is MessageRole.USER:
            return None
        if message.context.get("kind") == "question":
            return message
    return None


def _assistant(message: Message) -> LLMMessage | None:
    content: list[ContentBlock] = []
    if message.text:
        content.append(TextBlock(text=message.text))
    for call in _calls(message.context):
        content.append(
            ToolUseBlock(
                id=str(call.get("id", "")),
                name=str(call.get("name", "")),
                input=dict(call.get("input") or {}),
            )
        )
    if not content:
        return None
    return LLMMessage(role="assistant", content=content)


def _calls(context: dict[str, Any]) -> list[dict[str, Any]]:
    raw = context.get("tool_calls") or []
    return [call for call in raw if isinstance(call, dict)]
