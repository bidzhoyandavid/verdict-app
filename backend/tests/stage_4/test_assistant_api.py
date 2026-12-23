"""API чата с ассистентом и поток ответа (этап 4, шаг 6): T10, S8.

К модели api не ходит: сообщение человека ложится в переписку, шаг агента
уходит задачей. Поэтому здесь проверяется путь «написал → задача поставлена →
воркер ответил → экран увидел ответ потоком», а сам ответ модели записан.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany, MakeUser, csrf
from tests.stage_4.conftest import Fixture, in_design, sign_in
from verdict.modules.assistant import service as assistant
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.schemas import LLMResponse, TextBlock, Usage
from verdict.modules.llm.service import LLMClient
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import MessageRole
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_4

API = "/api/v1"


def said(text: str) -> LLMResponse:
    return LLMResponse(
        model="fake-model",
        content=[TextBlock(text=text)],
        usage=Usage(input_tokens=1200, output_tokens=90),
    )


async def test_a_message_is_stored_and_the_step_is_queued(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)

    response = await api.post(
        f"{API}/tests/{test['id']}/messages",
        json={"text": "Помоги с дизайном"},
        headers=csrf(api),
    )

    assert response.status_code == 201, response.text
    assert response.json()["role"] == MessageRole.USER
    assert response.json()["author_id"] == str(people.product.id)

    chat = await api.get(f"{API}/tests/{test['id']}/messages")
    assert [message["text"] for message in chat.json()["messages"]] == ["Помоги с дизайном"]
    assert chat.json()["pending_question"] is None
    # Задача шага стоит в очереди: к модели пойдёт воркер, не api.
    queued = await db.scalar(
        __import__("sqlalchemy").text(
            "SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'assistant.step'"
        )
    )
    assert queued == 1


async def test_the_answer_of_the_worker_arrives_in_the_chat(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Any,
    people: Fixture,
) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)
    await api.post(f"{API}/tests/{test['id']}/messages", json={"text": "Начнём"}, headers=csrf(api))

    provider = FakeProvider([said("С чего начнём: эффект или аудитория?")], model="fake-model")
    await assistant.advance(
        db,
        sessions,
        request=assistant.StepRequest(
            company_id=people.company_id,
            test_id=uuid.UUID(test["id"]),
            actor_id=people.product.id,
            locale="ru",
        ),
        settings=settings,
        client=LLMClient(provider, sessions),
    )
    await db.commit()

    chat = await api.get(f"{API}/tests/{test['id']}/messages")

    assert chat.status_code == 200, chat.text
    roles = [message["role"] for message in chat.json()["messages"]]
    assert roles == [MessageRole.USER, MessageRole.ASSISTANT]
    assert chat.json()["tokens_used"] == 1290


async def test_the_stream_sends_new_messages_as_events(
    api: AsyncClient, db: AsyncSession, people: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SSE (tech-spec 5.1): экран читает появляющиеся сообщения, не опрашивая чат."""
    from verdict.modules.assistant import router as chat_router

    # Подключение живёт две минуты; в тесте столько ждать нечего.
    monkeypatch.setattr(chat_router, "STREAM_SECONDS", 5.0)
    await sign_in(api, people.product)
    test = await in_design(api, people)
    first = await api.post(
        f"{API}/tests/{test['id']}/messages", json={"text": "Первое"}, headers=csrf(api)
    )

    async def answer_later() -> None:
        # Ответ появляется уже после подписки: ровно так ведёт себя воркер.
        await asyncio.sleep(0.2)
        await tests.add_message(
            db,
            company_id=people.company_id,
            test_id=uuid.UUID(test["id"]),
            role=MessageRole.ASSISTANT,
            text="Отвечаю по плану",
            context={"model": "fake-model"},
        )
        await db.commit()

    events: list[dict[str, Any]] = []
    task = asyncio.create_task(answer_later())
    async with api.stream(
        "GET", f"{API}/tests/{test['id']}/stream", params={"after": first.json()["id"]}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line.removeprefix("data: ")))
                break
    await task

    assert [event["text"] for event in events] == ["Отвечаю по плану"]
    assert events[0]["role"] == MessageRole.ASSISTANT


async def test_a_watcher_may_read_the_chat_but_not_write_to_it(
    api: AsyncClient, people: Fixture
) -> None:
    """Дизайн ведёт автор; остальные смотрят (S8)."""
    await sign_in(api, people.product)
    test = await in_design(api, people)
    await api.post(f"{API}/tests/{test['id']}/messages", json={"text": "Моё"}, headers=csrf(api))

    await sign_in(api, people.owner)
    read = await api.get(f"{API}/tests/{test['id']}/messages")
    written = await api.post(
        f"{API}/tests/{test['id']}/messages", json={"text": "Чужое"}, headers=csrf(api)
    )

    assert read.status_code == 200
    assert [message["text"] for message in read.json()["messages"]] == ["Моё"]
    assert written.status_code == 403
    assert written.json()["code"] == "test_not_author"


async def test_the_chat_of_another_company_is_not_found(
    api: AsyncClient, people: Fixture, make_user: MakeUser, make_company: MakeCompany
) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)

    stranger = await make_company()
    outsider = await make_user(company_id=stranger.company.id)
    await sign_in(api, outsider)

    response = await api.get(f"{API}/tests/{test['id']}/messages")

    assert response.status_code == 404


async def test_the_assistant_refuses_a_running_test(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.product)
    created = await in_design(api, people)
    test = await tests.get_test(db, company_id=people.company_id, test_id=uuid.UUID(created["id"]))
    test.status = Status.RUNNING
    await db.commit()

    response = await api.post(
        f"{API}/tests/{created['id']}/messages",
        json={"text": "Привет"},
        headers=csrf(api),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "assistant_not_in_design"
