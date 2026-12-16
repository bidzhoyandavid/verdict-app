"""17.2: заглушка модели с записанными ответами и журнал запросов к модели.

tech-spec 15.1: фиктивный провайдер падает, если в запрос попали строки данных.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from verdict.config import Settings
from verdict.core.ids import new_id
from verdict.modules.llm import service as llm
from verdict.modules.llm.errors import MESSAGES, LLMError, LLMErrorCode
from verdict.modules.llm.fake import FakeProvider, FakeProviderExhaustedError, RecordedStep
from verdict.modules.llm.guard import DataLeakError
from verdict.modules.llm.provider import get_provider
from verdict.modules.llm.schemas import (
    LLMRequest,
    LLMResponse,
    Message,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Usage,
)
from verdict.modules.llm.service import CallContext, LLMClient

pytestmark = pytest.mark.stage_0

RECORDINGS = Path(__file__).parents[1] / "llm_recordings"

GET_SCHEMA = ToolSpec(
    name="get_schema",
    description="Схема таблицы",
    input_schema={"type": "object", "properties": {"table": {"type": "string"}}},
)


def ask(text: str = "Какие колонки в orders?") -> LLMRequest:
    return LLMRequest(system="Ты помощник аналитика.", messages=[Message.user(text)])


def answer(text: str = "Готово.") -> LLMResponse:
    return LLMResponse(model="fake-model", content=[TextBlock(text=text)])


@pytest.fixture
def sessions(db: AsyncSession) -> async_sessionmaker[AsyncSession]:
    # Журнал пишет своей транзакцией. В тесте — на соединении тестовой транзакции:
    # его commit фиксирует только savepoint, а откат после теста убирает всё.
    return async_sessionmaker(
        bind=cast(AsyncConnection, db.bind),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )


# --- фиктивный провайдер -------------------------------------------------------


async def test_fake_replays_recording_in_order_and_keeps_requests() -> None:
    provider = FakeProvider.from_file(RECORDINGS / "stage_0_tool_roundtrip.json")

    first = await provider.complete(ask())
    second_request = LLMRequest(
        messages=[
            Message.user("Какие колонки в orders?"),
            Message(role="assistant", content=first.content),
            Message(
                role="user",
                content=[ToolResultBlock(tool_use_id="call_1", content='["user_id","amount"]')],
            ),
        ],
        tools=[GET_SCHEMA],
    )
    second = await provider.complete(second_request)

    assert first.stop_reason == "tool_use"
    assert [call.name for call in first.tool_calls] == ["get_schema"]
    assert first.tool_calls[0].input == {"table": "orders"}
    assert second.stop_reason == "end_turn"
    assert "user_id" in second.text
    assert provider.requests == [ask(), second_request]
    assert provider.remaining == 0


async def test_fake_fails_on_unexpected_extra_call() -> None:
    provider = FakeProvider([answer()])
    await provider.complete(ask())

    with pytest.raises(FakeProviderExhaustedError, match="#2"):
        await provider.complete(ask())


async def test_fake_replays_recorded_provider_error(tmp_path: Path) -> None:
    recording = tmp_path / "error.json"
    recording.write_text(
        '{"steps": [{"error": "llm_rate_limited", "error_detail": "429 Too Many Requests"}]}',
        encoding="utf-8",
    )
    provider = FakeProvider.from_file(recording)

    with pytest.raises(LLMError) as raised:
        await provider.complete(ask())

    assert raised.value.code is LLMErrorCode.RATE_LIMITED
    assert raised.value.detail == "429 Too Many Requests"


async def test_fake_without_recording_answers_with_stub_for_dev() -> None:
    provider = FakeProvider()

    first = await provider.complete(ask())
    second = await provider.complete(ask())

    assert "LLM_PROVIDER=fake" in first.text
    assert second == first
    assert len(provider.requests) == 2


@pytest.mark.parametrize(
    "step",
    [{}, {"response": answer().model_dump(), "error": "llm_auth"}],
    ids=["empty", "both"],
)
def test_recorded_step_is_either_response_or_error(step: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RecordedStep.model_validate(step)


# --- данные не уходят в модель -------------------------------------------------

# Синтетические значения «из строк демо-данных»: email, id пользователя, номер заказа.
FORBIDDEN = ["anna.k@example.org", "user_7f3a9c", 48213377]


def _leaky_requests() -> dict[str, LLMRequest]:
    return {
        "system": LLMRequest(system="Контекст: anna.k@example.org", messages=[Message.user("?")]),
        "user_text": ask("Посмотри пользователя user_7f3a9c"),
        "tool_input": LLMRequest(
            messages=[
                Message(
                    role="assistant",
                    content=[
                        ToolUseBlock(
                            id="c1", name="run_query", input={"filter": {"ids": [48213377]}}
                        )
                    ],
                )
            ]
        ),
        "tool_result": LLMRequest(
            messages=[
                Message(
                    role="user",
                    content=[
                        ToolResultBlock(
                            tool_use_id="c1", content='[{"email": "anna.k@example.org"}]'
                        )
                    ],
                )
            ]
        ),
    }


@pytest.mark.parametrize("where", list(_leaky_requests()))
async def test_fake_fails_when_data_rows_reach_the_model(where: str) -> None:
    provider = FakeProvider([answer()], forbidden=FORBIDDEN)

    with pytest.raises(DataLeakError):
        await provider.complete(_leaky_requests()[where])

    # Запрос с утечкой не считается сделанным: записанный ответ не израсходован.
    assert provider.requests == []
    assert provider.remaining == 1


async def test_aggregates_and_schema_pass_the_guard() -> None:
    provider = FakeProvider([answer()], forbidden=FORBIDDEN)
    request = LLMRequest(
        system="Схема: orders(user_id uuid, amount numeric)",
        messages=[
            Message.user("Конверсия по группам?"),
            Message(
                role="user",
                content=[
                    ToolResultBlock(
                        tool_use_id="c1",
                        content='{"control": {"n": 10412, "rate": 0.031}, "treatment": {"n": 99}}',
                    )
                ],
            ),
        ],
        tools=[GET_SCHEMA],
    )

    await provider.complete(request)

    assert provider.requests == [request]


def test_short_forbidden_values_are_rejected() -> None:
    with pytest.raises(ValueError, match="shorter"):
        FakeProvider(forbidden=["12"])


# --- журнал вызовов ------------------------------------------------------------


async def test_client_journals_successful_call(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    company, test = new_id(), new_id()
    reply = LLMResponse(
        model="fake-model-2",
        stop_reason="tool_use",
        usage=Usage(input_tokens=120, output_tokens=18),
        content=[ToolUseBlock(id="c1", name="get_schema", input={"table": "orders"})],
    )
    client = LLMClient(FakeProvider([reply]), sessions)

    response = await client.complete(
        ask(), context=CallContext(purpose="assistant", company_id=company, test_id=test)
    )

    [call] = await llm.recent_calls(db, company_id=company)
    assert response == reply
    assert (call.provider, call.model, call.status, call.error_code) == (
        "fake",
        "fake-model-2",
        "ok",
        None,
    )
    assert (call.purpose, call.test_id) == ("assistant", test)
    assert (call.input_tokens, call.output_tokens) == (120, 18)
    assert call.stop_reason == "tool_use"
    assert call.tool_calls == ["get_schema"]
    assert call.duration_ms >= 0
    assert LLMRequest.model_validate(call.request) == ask()
    assert LLMResponse.model_validate(call.response) == reply


async def test_client_journals_provider_error_and_reraises(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    company = new_id()
    provider = FakeProvider([LLMError(LLMErrorCode.OUT_OF_CREDIT, "credit balance is too low")])
    client = LLMClient(provider, sessions)

    with pytest.raises(LLMError):
        await client.complete(ask(), context=CallContext(purpose="assistant", company_id=company))

    [call] = await llm.recent_calls(db, company_id=company)
    assert (call.status, call.error_code) == ("error", "llm_out_of_credit")
    assert call.model == "fake-model"
    assert call.response is None
    assert (call.input_tokens, call.output_tokens) == (0, 0)


async def test_journal_is_isolated_by_company(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    company_a, company_b = new_id(), new_id()
    client = LLMClient(FakeProvider([answer("A"), answer("B"), answer("-")]), sessions)

    await client.complete(ask(), context=CallContext(purpose="assistant", company_id=company_a))
    await client.complete(ask(), context=CallContext(purpose="assistant", company_id=company_b))
    await client.complete(ask(), context=CallContext(purpose="model_check"))

    calls_a = await llm.recent_calls(db, company_id=company_a)
    no_company = await llm.recent_calls(db, company_id=None)
    assert [call.company_id for call in calls_a] == [company_a]
    assert "model_check" in {call.purpose for call in no_company}
    assert all(call.company_id is None for call in no_company)


async def test_call_log_has_metadata_but_not_prompt_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    client = LLMClient(FakeProvider([answer("ответ модели")]), sessions)

    with capture_logs() as logs:
        await client.complete(
            ask("секретный вопрос продакта"), context=CallContext(purpose="assistant")
        )

    [event] = [entry for entry in logs if entry["event"] == "llm_call"]
    assert event["status"] == "ok"
    assert event["provider"] == "fake"
    assert "секретный вопрос" not in str(logs)
    assert "ответ модели" not in str(logs)


# --- ошибки и выбор провайдера ----------------------------------------------------


@pytest.mark.parametrize("code", list(LLMErrorCode))
def test_every_error_code_has_ru_and_en_message(code: LLMErrorCode) -> None:
    assert MESSAGES[code]["ru"].strip()
    assert MESSAGES[code]["en"].strip()


def test_error_message_by_locale_and_detail_trimmed() -> None:
    error = LLMError(LLMErrorCode.AUTH, "x" * 2000)

    assert error.message("ru") == "Ключ API модели отклонён."
    assert error.message("de") == error.message("en")
    assert len(error.detail) == 500


def test_get_provider_fake(settings: Settings) -> None:
    provider = get_provider(settings.model_copy(update={"llm_provider": "fake", "llm_model": ""}))

    assert isinstance(provider, FakeProvider)
    assert provider.model == "fake-model"


def test_get_provider_real_ones_arrive_in_stage_4(settings: Settings) -> None:
    with pytest.raises(LLMError) as raised:
        get_provider(settings.model_copy(update={"llm_provider": "anthropic"}))

    assert raised.value.code is LLMErrorCode.UNSUPPORTED_PROVIDER
