"""API чата с ассистентом: /api/v1/tests/{id}/messages и поток ответа (T10, S8).

API к модели не ходит (tech-spec 3.1): сообщение человека ложится в переписку,
шаг агента уходит задачей в воркер, а экран читает появляющиеся сообщения
потоком SSE.

Почему поток читает таблицу, а не слушает воркер: состояние разговора и так
целиком в `message`, и опрос таблицы переживает перезапуск и api, и воркера.
Канал в памяти процесса пришлось бы объявлять работающим только в одном
экземпляре api — обещание, которого развёртывание не даёт.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.assistant import conversation, service, tasks
from verdict.modules.assistant.schemas import ChatOut, MessageIn, MessageOut, StartedOut
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.llm import service as llm
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission
from verdict.modules.tests import service as tests
from verdict.modules.tests.deps import ViewTests, visible_test
from verdict.modules.tests.models import Message
from verdict.modules.tests.schemas import StoryIn

# Переписка видна тем же, кому виден тест (раздел 16).
router = APIRouter(
    prefix="/tests/{test_id}", tags=["assistant"], dependencies=[Depends(visible_test)]
)

# «Новый тест» — без теста в адресе: его ещё нет, проверять видимость нечего.
start_router = APIRouter(prefix="/tests", tags=["assistant"])

ManageTests = Annotated[Principal, Depends(requires(Permission.MANAGE_TESTS))]

# Сколько ждать новых сообщений в одном подключении и как часто смотреть.
STREAM_SECONDS = 120.0
POLL_SECONDS = 0.5
# Пустая строка комментария: держит соединение открытым через прокси.
HEARTBEAT = ": keep-alive\n\n"


def _message_out(message: Message) -> MessageOut:
    return MessageOut(
        id=message.id,
        role=message.role,
        text=message.text,
        context=dict(message.context or {}),
        author_id=message.author_id,
        created_at=message.created_at,
    )


@start_router.post("/start", response_model=StartedOut, status_code=status.HTTP_201_CREATED)
async def start(payload: StoryIn, session: DbSession, principal: ManageTests) -> StartedOut:
    """«Новый тест» с разговора: тест в дизайне, рассказ — первая реплика, шаг — воркеру."""
    test = await service.start(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        team_id=payload.team_id,
        story=payload.text,
    )
    await session.commit()
    await tasks.step_later(
        company_id=principal.user.company_id,
        test_id=test.id,
        actor_id=principal.user.id,
        locale=principal.user.locale,
    )
    return StartedOut(id=test.id)


@router.get("/messages", response_model=ChatOut)
async def chat(test_id: uuid.UUID, session: DbSession, principal: ViewTests) -> ChatOut:
    """Переписка теста целиком (S8): её читают все, кто видит тест."""
    company_id = principal.user.company_id
    messages = await tests.list_messages(session, company_id=company_id, test_id=test_id)
    pending = conversation.pending_question(messages)
    return ChatOut(
        messages=[_message_out(message) for message in messages],
        pending_question=_message_out(pending) if pending else None,
        tokens_used=await llm.tokens_used(session, company_id=company_id, test_id=test_id),
    )


@router.post("/messages", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
async def send(
    test_id: uuid.UUID, payload: MessageIn, session: DbSession, principal: ManageTests
) -> MessageOut:
    """Реплика человека и шаг агента задачей (T10).

    Задача ставится после commit: до него воркер не увидел бы сообщения, а
    разговор начался бы с пустой переписки.
    """
    company_id = principal.user.company_id
    message_id = await service.send_message(
        session,
        company_id=company_id,
        test_id=test_id,
        actor_id=principal.user.id,
        text=payload.text,
    )
    await session.commit()
    await tasks.step_later(
        company_id=company_id,
        test_id=test_id,
        actor_id=principal.user.id,
        locale=principal.user.locale,
    )
    message = await tests.get_message(session, company_id=company_id, message_id=message_id)
    return _message_out(message)


@router.get("/stream")
async def stream(
    test_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    after: uuid.UUID | None = None,
) -> StreamingResponse:
    """Поток новых сообщений теста (SSE, tech-spec 5.1).

    `after` — последнее сообщение, которое экран уже показал: после обрыва
    связи он продолжает с него, а не перечитывает разговор заново.
    """
    company_id = principal.user.company_id
    return StreamingResponse(
        _events(session, company_id=company_id, test_id=test_id, after=after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _events(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    after: uuid.UUID | None,
) -> AsyncIterator[str]:
    last = after
    deadline = asyncio.get_running_loop().time() + STREAM_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        # Транзакция одна на весь поток, и это верно: PostgreSQL в READ
        # COMMITTED даёт каждому запросу свежий снимок, поэтому строки воркера
        # видны без переоткрытия, а чужие транзакции поток не рвёт.
        fresh = await tests.list_messages_after(
            session, company_id=company_id, test_id=test_id, after=last
        )
        for message in fresh:
            last = message.id
            yield _sse(_message_out(message))
        if not fresh:
            yield HEARTBEAT
        await asyncio.sleep(POLL_SECONDS)


def _sse(message: MessageOut) -> str:
    return f"event: message\ndata: {message.model_dump_json()}\n\n"
