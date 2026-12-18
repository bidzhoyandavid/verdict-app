"""Провайдеры модели: перевод формата, разбор отказов, цена, «Проверить модель» (F10).

Сети здесь нет: клиенты SDK подменяются заглушками, которые отдают заранее
собранный ответ или поднимают настоящее исключение SDK. Проверяется наше —
перевод формата в обе стороны и перевод ошибок в коды, с которыми человек
может что-то сделать.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import anthropic
import httpx
import openai
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.config import Settings
from verdict.modules.llm import pricing
from verdict.modules.llm import service as llm
from verdict.modules.llm.errors import LLMError, LLMErrorCode
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.provider import get_provider
from verdict.modules.llm.providers import claude, openai_chat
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

pytestmark = pytest.mark.stage_4

TOOL = ToolSpec(
    name="get_schema",
    description="Схема таблиц",
    input_schema={"type": "object", "properties": {"table": {"type": "string"}}},
)


class Recorder:
    """Заглушка клиента SDK: запоминает запрос, отдаёт ответ или поднимает ошибку."""

    def __init__(self, answer: Any = None, error: Exception | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.messages = self
        self.chat = self
        self.completions = self

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.answer


class Box:
    """Ответ SDK: объект с атрибутами, как у настоящих моделей ответа."""

    def __init__(self, **fields: Any) -> None:
        self.__dict__.update(fields)


def claude_answer(**overrides: Any) -> Box:
    fields: dict[str, Any] = {
        "model": "claude-sonnet-4-20260514",
        "stop_reason": "tool_use",
        "usage": Box(input_tokens=1200, output_tokens=80),
        "content": [
            Box(type="text", text="Смотрю схему"),
            Box(type="tool_use", id="toolu_1", name="get_schema", input={"table": "shop.orders"}),
            # Блок, которого в нашем формате нет: он должен быть пропущен.
            Box(type="thinking", thinking="…"),
        ],
    }
    fields.update(overrides)
    return Box(**fields)


def chat_answer(arguments: str = '{"table": "shop.orders"}', **overrides: Any) -> Box:
    fields: dict[str, Any] = {
        "model": "gpt-4.1-2026-04-14",
        "usage": Box(prompt_tokens=900, completion_tokens=40),
        "choices": [
            Box(
                finish_reason="tool_calls",
                message=Box(
                    content="Смотрю схему",
                    tool_calls=[
                        Box(
                            id="call_1",
                            function=Box(name="get_schema", arguments=arguments),
                        )
                    ],
                ),
            )
        ],
    }
    fields.update(overrides)
    return Box(**fields)


def request_with_tool_result() -> LLMRequest:
    return LLMRequest(
        system="Ты ассистент Verdict",
        messages=[
            Message.user("Какая конверсия за неделю?"),
            Message(
                role="assistant",
                content=[ToolUseBlock(id="toolu_1", name="get_schema", input={"table": "orders"})],
            ),
            Message(
                role="user",
                content=[ToolResultBlock(tool_use_id="toolu_1", content="shop.orders: id, amount")],
            ),
        ],
        tools=[TOOL],
        max_tokens=1024,
    )


def api_error(cls: Any, status: int, message: str) -> Exception:
    """Исключение SDK с нужным классом: конструкторы требуют request и response.

    Класс берётся как `Any`: у SDK свои сигнатуры и даже свой httpx, и
    описывать их в тесте значит повторять их внутренности.
    """
    request = httpx.Request("POST", "https://example.test/v1/messages")
    response = httpx.Response(status_code=status, request=request, json={"error": message})
    error: Exception = cls(message, response=response, body=None)
    return error


def connection_error(cls: Any) -> Exception:
    """Обрыв связи: у этого исключения SDK нет ответа, только запрос."""
    error: Exception = cls(request=httpx.Request("POST", "https://example.test"))
    return error


# --- Claude: Anthropic, Bedrock, Vertex ----------------------------------------------


async def test_claude_translates_the_request_and_the_answer() -> None:
    client = Recorder(answer=claude_answer())
    provider = claude.ClaudeProvider(name="anthropic", model="claude-sonnet-4", client=client)

    response = await provider.complete(request_with_tool_result())

    sent = client.calls[0]
    assert sent["model"] == "claude-sonnet-4"
    assert sent["system"] == "Ты ассистент Verdict"
    assert sent["max_tokens"] == 1024
    assert sent["tools"][0]["name"] == "get_schema"
    # Результат инструмента остаётся внутри сообщения — так устроен этот формат.
    assert sent["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_1",
        "content": "shop.orders: id, amount",
        "is_error": False,
    }

    assert response.text == "Смотрю схему"
    assert [call.name for call in response.tool_calls] == ["get_schema"]
    assert response.tool_calls[0].input == {"table": "shop.orders"}
    assert response.stop_reason == "tool_use"
    assert response.usage.input_tokens == 1200
    # Модель в ответе — та, что реально ответила, а не та, что просили.
    assert response.model == "claude-sonnet-4-20260514"


async def test_claude_without_tools_sends_none() -> None:
    client = Recorder(answer=claude_answer(content=[Box(type="text", text="Готово")]))
    provider = claude.ClaudeProvider(name="anthropic", model="claude-sonnet-4", client=client)

    response = await provider.complete(LLMRequest(messages=[Message.user("Привет")], max_tokens=64))

    assert client.calls[0]["tools"] is claude.NOT_GIVEN
    assert client.calls[0]["system"] is claude.NOT_GIVEN
    assert response.text == "Готово"


async def test_claude_maps_unknown_stop_reason_to_end_turn() -> None:
    client = Recorder(
        answer=claude_answer(stop_reason="refusal", content=[Box(type="text", text="нет")])
    )
    provider = claude.ClaudeProvider(name="anthropic", model="claude-sonnet-4", client=client)

    response = await provider.complete(LLMRequest(messages=[Message.user("?")]))

    assert response.stop_reason == "end_turn"


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (api_error(anthropic.AuthenticationError, 401, "invalid key"), LLMErrorCode.AUTH),
        (
            api_error(anthropic.PermissionDeniedError, 403, "no access to model"),
            LLMErrorCode.NO_MODEL_ACCESS,
        ),
        (api_error(anthropic.NotFoundError, 404, "model not found"), LLMErrorCode.NO_MODEL_ACCESS),
        (api_error(anthropic.RateLimitError, 429, "slow down"), LLMErrorCode.RATE_LIMITED),
        (
            api_error(anthropic.BadRequestError, 400, "credit balance is too low"),
            LLMErrorCode.OUT_OF_CREDIT,
        ),
        (
            api_error(anthropic.BadRequestError, 400, "prompt is too long for context"),
            LLMErrorCode.CONTEXT_TOO_LONG,
        ),
        (api_error(anthropic.InternalServerError, 500, "overloaded"), LLMErrorCode.OVERLOADED),
        (
            connection_error(anthropic.APIConnectionError),
            LLMErrorCode.UNAVAILABLE,
        ),
        (RuntimeError("что-то совсем своё"), LLMErrorCode.BAD_RESPONSE),
    ],
)
async def test_claude_turns_sdk_failures_into_codes(
    exception: Exception, expected: LLMErrorCode
) -> None:
    client = Recorder(error=exception)
    provider = claude.ClaudeProvider(name="anthropic", model="claude-sonnet-4", client=client)

    with pytest.raises(LLMError) as failure:
        await provider.complete(LLMRequest(messages=[Message.user("?")]))

    assert failure.value.code is expected
    # Сырой текст провайдера остаётся для журнала, но не для человека.
    assert failure.value.detail


# --- Azure OpenAI и совместимые -------------------------------------------------------


async def test_chat_format_moves_tool_results_into_their_own_messages() -> None:
    client = Recorder(answer=chat_answer())
    provider = openai_chat.OpenAIChatProvider(
        name="openai_compatible", model="gpt-4.1", client=client
    )

    response = await provider.complete(request_with_tool_result())

    sent = client.calls[0]
    roles = [message["role"] for message in sent["messages"]]
    # system, вопрос человека, ход модели с вызовом, отдельное сообщение tool.
    assert roles == ["system", "user", "assistant", "tool"]
    assert sent["messages"][3]["tool_call_id"] == "toolu_1"
    assert json.loads(sent["messages"][2]["tool_calls"][0]["function"]["arguments"]) == {
        "table": "orders"
    }
    assert sent["tools"][0]["function"]["name"] == "get_schema"

    assert response.text == "Смотрю схему"
    assert response.tool_calls[0].input == {"table": "shop.orders"}
    assert response.stop_reason == "tool_use"
    assert response.usage.output_tokens == 40


async def test_chat_broken_tool_arguments_are_a_model_failure() -> None:
    client = Recorder(answer=chat_answer(arguments="{не json"))
    provider = openai_chat.OpenAIChatProvider(name="azure_openai", model="dep", client=client)

    with pytest.raises(LLMError) as failure:
        await provider.complete(LLMRequest(messages=[Message.user("?")]))

    assert failure.value.code is LLMErrorCode.BAD_RESPONSE


async def test_chat_empty_answer_is_a_model_failure() -> None:
    client = Recorder(answer=Box(model="gpt-4.1", choices=[], usage=None))
    provider = openai_chat.OpenAIChatProvider(name="azure_openai", model="dep", client=client)

    with pytest.raises(LLMError) as failure:
        await provider.complete(LLMRequest(messages=[Message.user("?")]))

    assert failure.value.code is LLMErrorCode.BAD_RESPONSE


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (api_error(openai.AuthenticationError, 401, "bad key"), LLMErrorCode.AUTH),
        (
            api_error(openai.NotFoundError, 404, "deployment not found"),
            LLMErrorCode.NO_MODEL_ACCESS,
        ),
        (
            api_error(openai.RateLimitError, 429, "insufficient_quota"),
            LLMErrorCode.OUT_OF_CREDIT,
        ),
        (api_error(openai.RateLimitError, 429, "too many requests"), LLMErrorCode.RATE_LIMITED),
        (
            api_error(openai.BadRequestError, 400, "maximum context length"),
            LLMErrorCode.CONTEXT_TOO_LONG,
        ),
        (api_error(openai.InternalServerError, 500, "server error"), LLMErrorCode.OVERLOADED),
    ],
)
async def test_chat_turns_sdk_failures_into_codes(
    exception: Exception, expected: LLMErrorCode
) -> None:
    client = Recorder(error=exception)
    provider = openai_chat.OpenAIChatProvider(name="azure_openai", model="dep", client=client)

    with pytest.raises(LLMError) as failure:
        await provider.complete(LLMRequest(messages=[Message.user("?")]))

    assert failure.value.code is expected


# --- выбор провайдера по настройкам ----------------------------------------------------


def settings_with(**fields: Any) -> Settings:
    return Settings(
        database_url="postgresql://verdict:verdict@localhost:5433/verdict",
        secret_key=SecretStr("test secret"),
        encryption_keys=SecretStr("dmVyZGljdC10ZXN0LWVuY3J5cHRpb24ta2V5LTAwMDE="),
        **fields,
    )


def test_fake_provider_is_the_default() -> None:
    provider = get_provider(settings_with())

    assert isinstance(provider, FakeProvider)


def test_anthropic_provider_is_built_from_settings() -> None:
    provider = get_provider(
        settings_with(
            llm_provider="anthropic",
            llm_model="claude-sonnet-4",
            llm_api_key=SecretStr("sk-test-not-a-real-key"),
        )
    )

    assert provider.name == "anthropic"
    assert provider.model == "claude-sonnet-4"


def test_anthropic_without_a_key_says_what_is_missing() -> None:
    with pytest.raises(LLMError) as failure:
        get_provider(settings_with(llm_provider="anthropic", llm_model="claude-sonnet-4"))

    assert failure.value.code is LLMErrorCode.NOT_CONFIGURED
    assert failure.value.detail == "llm_api_key"


def test_azure_without_an_endpoint_says_what_is_missing() -> None:
    with pytest.raises(LLMError) as failure:
        get_provider(
            settings_with(
                llm_provider="azure_openai",
                llm_model="my-deployment",
                llm_api_key=SecretStr("azure-test-key"),
            )
        )

    assert failure.value.code is LLMErrorCode.NOT_CONFIGURED
    assert failure.value.detail == "llm_base_url"


def test_local_model_needs_no_key() -> None:
    provider = get_provider(
        settings_with(
            llm_provider="openai_compatible",
            llm_model="qwen2.5-72b",
            llm_base_url="http://127.0.0.1:8000/v1",
        )
    )

    assert provider.name == "openai_compatible"


def test_provider_without_a_model_says_what_is_missing() -> None:
    with pytest.raises(LLMError) as failure:
        get_provider(settings_with(llm_provider="anthropic", llm_api_key=SecretStr("sk-test-key")))

    assert failure.value.code is LLMErrorCode.NOT_CONFIGURED
    assert failure.value.detail == "llm_model"


# --- цена ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        "claude-sonnet-4-20260514",
        "anthropic.claude-sonnet-4-v1:0",
        "publishers/anthropic/models/claude-sonnet-4",
    ],
)
def test_price_is_found_despite_version_and_cloud_prefixes(model: str) -> None:
    assert pricing.price_of(model) == (3.0, 15.0)


def test_longest_match_wins_so_mini_is_not_priced_as_the_big_model() -> None:
    assert pricing.price_of("gpt-4.1-mini-2026-01") == (0.40, 1.60)


def test_unknown_model_has_no_price_and_that_is_not_an_error() -> None:
    assert pricing.price_of("some-local-model") is None
    assert pricing.cost_of(model="some-local-model", input_tokens=1000, output_tokens=10) is None


def test_cost_is_counted_per_million_tokens() -> None:
    cost = pricing.cost_of(model="claude-sonnet-4", input_tokens=1_000_000, output_tokens=100_000)

    assert cost is not None
    assert cost.input_usd == pytest.approx(3.0)
    assert cost.output_usd == pytest.approx(1.5)
    assert cost.total_usd == pytest.approx(4.5)


# --- «Проверить модель» -----------------------------------------------------------------


async def test_model_check_sees_that_tools_work(
    sessions: async_sessionmaker[AsyncSession], db: AsyncSession
) -> None:
    provider = FakeProvider(
        [
            LLMResponse(
                model="fake-model",
                content=[ToolUseBlock(id="probe", name="report_ready", input={"ok": True})],
                stop_reason="tool_use",
                usage=Usage(input_tokens=40, output_tokens=8),
            )
        ],
        model="fake-model",
    )

    result = await llm.check_model(provider, sessions)

    assert result.ok is True
    assert result.tools_supported is True
    assert result.input_tokens == 40
    # Цена фиктивной модели неизвестна — и это не мешает проверке.
    assert result.cost_usd is None

    # Проверка — оплаченный вызов, поэтому она видна в журнале.
    calls = await llm.recent_calls(db, company_id=None)
    assert [call.purpose for call in calls][:1] == ["model_check"]


async def test_model_check_reports_a_model_without_tools(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    provider = FakeProvider(
        [
            LLMResponse(
                model="fake-model",
                content=[TextBlock(text="Конечно, я готов!")],
                usage=Usage(input_tokens=30, output_tokens=6),
            )
        ],
        model="fake-model",
    )

    result = await llm.check_model(provider, sessions)

    assert result.ok is True
    assert result.tools_supported is False


async def test_model_check_turns_a_refusal_into_a_readable_answer(
    sessions: async_sessionmaker[AsyncSession], db: AsyncSession
) -> None:
    provider = FakeProvider(
        [LLMError(LLMErrorCode.AUTH, "invalid x-api-key")],
        model="fake-model",
    )

    result = await llm.check_model(provider, sessions)

    assert result.ok is False
    assert result.error_code == "llm_auth"
    assert result.tools_supported is False
    # Отказ тоже попадает в журнал: по нему видно, что ключ не работает.
    calls = await llm.recent_calls(db, company_id=None)
    assert calls[0].status == "error"


async def test_cost_of_a_priced_model_lands_in_the_journal(
    sessions: async_sessionmaker[AsyncSession], db: AsyncSession
) -> None:
    provider = FakeProvider(
        [
            LLMResponse(
                model="claude-sonnet-4",
                content=[TextBlock(text="ответ")],
                usage=Usage(input_tokens=1_000_000, output_tokens=100_000),
            )
        ],
        model="claude-sonnet-4",
    )
    client = llm.LLMClient(provider, sessions)

    await client.complete(
        LLMRequest(messages=[Message.user("?")]),
        context=llm.CallContext(purpose="design", company_id=None),
    )

    calls = await llm.recent_calls(db, company_id=None)
    assert float(calls[0].cost_usd or 0) == pytest.approx(4.5)


# --- команда `verdict llm check` --------------------------------------------------------


@contextlib.asynccontextmanager
async def _given_sessions(
    sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Подмена `admin._sessions`: своё подключение команде в тестах не нужно."""
    yield sessions


async def test_llm_check_passes_when_the_model_calls_tools(
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from verdict import admin

    provider = FakeProvider(
        [
            LLMResponse(
                model="claude-sonnet-4",
                content=[ToolUseBlock(id="probe", name="report_ready", input={"ok": True})],
                stop_reason="tool_use",
                usage=Usage(input_tokens=1_000_000, output_tokens=100_000),
            )
        ],
        model="claude-sonnet-4",
    )
    monkeypatch.setattr(admin, "_sessions", lambda: _given_sessions(sessions))
    monkeypatch.setattr("verdict.modules.llm.provider.get_provider", lambda settings: provider)

    code = await admin.check_llm()

    assert code == 0
    printed = capsys.readouterr().out
    assert "tools supported: yes" in printed
    # Расход виден человеку прямо в команде: за токены платит он.
    assert "$4.500000" in printed


async def test_llm_check_fails_when_the_model_has_no_tools(
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Модель без вызова инструментов дизайн вести не может — это отказ."""
    from verdict import admin

    provider = FakeProvider(
        [
            LLMResponse(
                model="qwen2.5-7b",
                content=[TextBlock(text="Конечно, я готов!")],
                usage=Usage(input_tokens=30, output_tokens=6),
            )
        ],
        model="qwen2.5-7b",
    )
    monkeypatch.setattr(admin, "_sessions", lambda: _given_sessions(sessions))
    monkeypatch.setattr("verdict.modules.llm.provider.get_provider", lambda settings: provider)

    code = await admin.check_llm()

    assert code == 2
    assert "tools supported: no" in capsys.readouterr().out


async def test_llm_check_says_what_is_not_configured(
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from verdict import admin

    def refuse(settings: Settings) -> FakeProvider:
        raise LLMError(LLMErrorCode.NOT_CONFIGURED, "llm_model")

    monkeypatch.setattr(admin, "_sessions", lambda: _given_sessions(sessions))
    monkeypatch.setattr("verdict.modules.llm.provider.get_provider", refuse)

    code = await admin.check_llm()

    assert code == 1
    assert "llm_model" in capsys.readouterr().out


def test_llm_check_command_is_wired_to_the_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    from verdict import admin, cli

    async def answer() -> int:
        return 2

    monkeypatch.setattr(admin, "check_llm", answer)
    monkeypatch.setattr(cli, "_run", lambda main: asyncio.run(main()))

    with pytest.raises(SystemExit) as exit_code:
        cli.main(["llm", "check"])

    assert exit_code.value.code == 2
