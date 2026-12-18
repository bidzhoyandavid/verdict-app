"""Azure OpenAI и OpenAI-совместимые модели (F10, tech-spec 5.4).

Один код на оба: формат запроса у них общий, разница в клиенте — Azure знает
про развёртывания и версию API, «совместимый» живёт по `base_url` (OpenAI,
DeepSeek, vLLM, Ollama). Это и есть путь для клиента, которому нельзя наружу:
локальная модель отвечает по тому же протоколу.

Формат чата отличается от нашего сильнее, чем у Claude: вызовы инструментов
лежат рядом с сообщением, а не в его содержимом, а результат инструмента —
отдельная роль `tool`. Перевод туда и обратно — здесь, чтобы цикл ассистента
не знал, чья модель отвечает.
"""

from __future__ import annotations

import json
from typing import Any

from verdict.config import Settings
from verdict.modules.llm.errors import LLMError, LLMErrorCode
from verdict.modules.llm.schemas import (
    ContentBlock,
    LLMRequest,
    LLMResponse,
    Message,
    StopReason,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Usage,
)

STOP_REASONS: dict[str, StopReason] = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "end_turn",
}


class OpenAIChatProvider:
    """Провайдер поверх `chat.completions` — общий для Azure и совместимых."""

    def __init__(self, *, name: str, model: str, client: Any) -> None:
        self._name = name
        self._model = model
        self._client = client

    @property
    def name(self) -> str:
        return self._name

    @property
    def model(self) -> str:
        return self._model

    async def complete(self, request: LLMRequest) -> LLMResponse:
        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for message in request.messages:
            messages.extend(_messages(message))

        payload: dict[str, Any] = {
            "model": self._model,
            "max_completion_tokens": request.max_tokens,
            "messages": messages,
        }
        if request.tools:
            payload["tools"] = [_tool(tool) for tool in request.tools]

        try:
            answer = await self._client.chat.completions.create(**payload)
        except Exception as exc:
            raise translate_error(exc) from exc
        return _response(answer, fallback_model=self._model)


def _messages(message: Message) -> list[dict[str, Any]]:
    """Наше сообщение → одно или несколько сообщений формата чата.

    Результаты инструментов уходят отдельными сообщениями с ролью `tool`:
    держать их внутри пользовательского сообщения формат не умеет.
    """
    results = [block for block in message.content if isinstance(block, ToolResultBlock)]
    texts = [block.text for block in message.content if isinstance(block, TextBlock)]
    calls = [block for block in message.content if isinstance(block, ToolUseBlock)]

    out: list[dict[str, Any]] = [
        {
            "role": "tool",
            "tool_call_id": result.tool_use_id,
            "content": result.content,
        }
        for result in results
    ]

    if texts or calls:
        body: dict[str, Any] = {"role": message.role, "content": "\n".join(texts)}
        if calls:
            body["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.input)},
                }
                for call in calls
            ]
        out.append(body)
    return out


def _tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
        },
    }


def _response(answer: Any, *, fallback_model: str) -> LLMResponse:
    choices = getattr(answer, "choices", None) or []
    if not choices:
        raise LLMError(LLMErrorCode.BAD_RESPONSE, "no choices in response")
    choice = choices[0]
    message = getattr(choice, "message", None)

    content: list[ContentBlock] = []
    text = getattr(message, "content", "") or ""
    if text:
        content.append(TextBlock(text=text))
    for call in getattr(message, "tool_calls", None) or []:
        function = getattr(call, "function", None)
        raw = getattr(function, "arguments", "") or "{}"
        try:
            arguments = json.loads(raw)
        except json.JSONDecodeError as exc:
            # Аргументы инструмента приходят строкой JSON: сломанную строку
            # цикл разобрать не сможет, и это отказ модели, а не инструмента.
            raise LLMError(LLMErrorCode.BAD_RESPONSE, f"tool arguments: {exc}") from exc
        if not isinstance(arguments, dict):
            raise LLMError(LLMErrorCode.BAD_RESPONSE, "tool arguments are not an object")
        content.append(
            ToolUseBlock(
                id=getattr(call, "id", "") or "call",
                name=getattr(function, "name", "") or "",
                input=arguments,
            )
        )

    usage = getattr(answer, "usage", None)
    return LLMResponse(
        model=getattr(answer, "model", "") or fallback_model,
        content=content,
        stop_reason=STOP_REASONS.get(getattr(choice, "finish_reason", "") or "", "end_turn"),
        usage=Usage(
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        ),
    )


def translate_error(exc: Exception) -> LLMError:
    """Исключение SDK OpenAI → наш код. Разбор по классам, как у Claude."""
    import openai

    detail = str(exc)
    if isinstance(exc, openai.AuthenticationError):
        return LLMError(LLMErrorCode.AUTH, detail)
    if isinstance(exc, openai.PermissionDeniedError):
        return LLMError(LLMErrorCode.NO_MODEL_ACCESS, detail)
    if isinstance(exc, openai.NotFoundError):
        # У Azure это чаще всего неверное имя развёртывания, а не модели.
        return LLMError(LLMErrorCode.NO_MODEL_ACCESS, detail)
    if isinstance(exc, openai.RateLimitError):
        lowered = detail.lower()
        if "quota" in lowered or "billing" in lowered or "credit" in lowered:
            return LLMError(LLMErrorCode.OUT_OF_CREDIT, detail)
        return LLMError(LLMErrorCode.RATE_LIMITED, detail)
    if isinstance(exc, openai.BadRequestError):
        lowered = detail.lower()
        if "context" in lowered or "too long" in lowered or "maximum" in lowered:
            return LLMError(LLMErrorCode.CONTEXT_TOO_LONG, detail)
        return LLMError(LLMErrorCode.BAD_RESPONSE, detail)
    if isinstance(exc, openai.InternalServerError):
        return LLMError(LLMErrorCode.OVERLOADED, detail)
    if isinstance(exc, openai.APIConnectionError | openai.APITimeoutError):
        return LLMError(LLMErrorCode.UNAVAILABLE, detail)
    if isinstance(exc, openai.APIStatusError):
        return LLMError(LLMErrorCode.UNAVAILABLE, detail)
    return LLMError(LLMErrorCode.BAD_RESPONSE, detail)


def azure_provider(settings: Settings) -> OpenAIChatProvider:
    """Azure OpenAI: запросы остаются в подписке клиента."""
    import openai

    key = settings.llm_api_key.get_secret_value()
    if not key:
        raise LLMError(LLMErrorCode.NOT_CONFIGURED, "llm_api_key")
    if not settings.llm_base_url:
        # Адрес ресурса у каждой подписки свой, умолчания быть не может.
        raise LLMError(LLMErrorCode.NOT_CONFIGURED, "llm_base_url")
    client = openai.AsyncAzureOpenAI(
        api_key=key,
        azure_endpoint=settings.llm_base_url,
        api_version=settings.llm_api_version,
        timeout=settings.llm_timeout_seconds,
    )
    # В Azure «модель» — имя развёртывания; его и держим в llm_model.
    return OpenAIChatProvider(name="azure_openai", model=_model_of(settings), client=client)


def openai_compatible_provider(settings: Settings) -> OpenAIChatProvider:
    """OpenAI, DeepSeek, vLLM, Ollama — всё, что говорит на этом протоколе.

    Ключ необязателен: локальный сервер обычно не спрашивает его вовсе.
    """
    import openai

    client = openai.AsyncOpenAI(
        api_key=settings.llm_api_key.get_secret_value() or "not-needed",
        base_url=settings.llm_base_url or None,
        timeout=settings.llm_timeout_seconds,
    )
    return OpenAIChatProvider(name="openai_compatible", model=_model_of(settings), client=client)


def _model_of(settings: Settings) -> str:
    if not settings.llm_model:
        raise LLMError(LLMErrorCode.NOT_CONFIGURED, "llm_model")
    return settings.llm_model
