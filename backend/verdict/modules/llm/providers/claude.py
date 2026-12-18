"""Claude: Anthropic API, AWS Bedrock, Google Vertex AI (F10, tech-spec 5.4).

Три провайдера — один код: у них один формат сообщений и один SDK, разница
только в том, каким клиентом он создан и чьим ключом подписан. Разводить три
копии перевода формата значило бы чинить ошибку трижды.

Почему это важно клиенту: Bedrock и Vertex оставляют запросы в его облаке и
под его договором, который юристы уже согласовали, — поэтому они в MVP, а не
«как-нибудь потом».
"""

from __future__ import annotations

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
    ToolUseBlock,
    Usage,
)

# Ответ SDK → наш `stop_reason`. Чего нет в таблице, считаем концом хода:
# на поведении цикла это не сказывается, а падать из-за нового значения незачем.
STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "stop_sequence": "end_turn",
    "pause_turn": "end_turn",
}


class ClaudeProvider:
    """Общий провайдер для трёх способов звать Claude."""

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
        try:
            answer = await self._client.messages.create(
                model=self._model,
                max_tokens=request.max_tokens,
                system=request.system or NOT_GIVEN,
                messages=[_message(message) for message in request.messages],
                tools=[_tool(tool) for tool in request.tools] or NOT_GIVEN,
            )
        except Exception as exc:  # SDK поднимает своё дерево исключений
            raise translate_error(exc) from exc
        return _response(answer, fallback_model=self._model)


def _message(message: Message) -> dict[str, Any]:
    return {"role": message.role, "content": [_block(block) for block in message.content]}


def _block(block: ContentBlock) -> dict[str, Any]:
    if isinstance(block, TextBlock):
        return {"type": "text", "text": block.text}
    if isinstance(block, ToolUseBlock):
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    return {
        "type": "tool_result",
        "tool_use_id": block.tool_use_id,
        "content": block.content,
        "is_error": block.is_error,
    }


def _tool(tool: Any) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
    }


def _response(answer: Any, *, fallback_model: str) -> LLMResponse:
    content: list[ContentBlock] = []
    for block in getattr(answer, "content", []):
        kind = getattr(block, "type", "")
        if kind == "text":
            content.append(TextBlock(text=block.text))
        elif kind == "tool_use":
            content.append(
                ToolUseBlock(id=block.id, name=block.name, input=dict(block.input or {}))
            )
        # Прочие типы блоков (мысли модели, цитаты) в наш формат не входят:
        # цикл ассистента работает с текстом и вызовами инструментов.

    usage = getattr(answer, "usage", None)
    try:
        return LLMResponse(
            model=getattr(answer, "model", "") or fallback_model,
            content=content,
            stop_reason=STOP_REASONS.get(getattr(answer, "stop_reason", "") or "", "end_turn"),
            usage=Usage(
                input_tokens=getattr(usage, "input_tokens", 0) or 0,
                output_tokens=getattr(usage, "output_tokens", 0) or 0,
            ),
        )
    except ValueError as exc:  # pydantic: ответ не лёг в наш формат
        raise LLMError(LLMErrorCode.BAD_RESPONSE, str(exc)) from exc


def translate_error(exc: Exception) -> LLMError:
    """Исключение SDK → код, с которым человек может что-то сделать.

    Разбор идёт по типам SDK, а не по тексту сообщения: тексты меняются от
    версии к версии, а классы — нет. Сырой текст остаётся в `detail` для
    журнала, но наружу не показывается (см. `errors.py`).
    """
    import anthropic

    detail = str(exc)
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        # Отказ в доступе к модели выглядит как 403 с именем модели: для
        # человека это другая задача, чем «ключ неверный».
        code = (
            LLMErrorCode.NO_MODEL_ACCESS
            if isinstance(exc, anthropic.PermissionDeniedError)
            else LLMErrorCode.AUTH
        )
        return LLMError(code, detail)
    if isinstance(exc, anthropic.RateLimitError):
        return LLMError(LLMErrorCode.RATE_LIMITED, detail)
    if isinstance(exc, anthropic.BadRequestError):
        lowered = detail.lower()
        if "credit" in lowered or "billing" in lowered:
            return LLMError(LLMErrorCode.OUT_OF_CREDIT, detail)
        if "context" in lowered or "too long" in lowered or "max_tokens" in lowered:
            return LLMError(LLMErrorCode.CONTEXT_TOO_LONG, detail)
        return LLMError(LLMErrorCode.BAD_RESPONSE, detail)
    if isinstance(exc, anthropic.NotFoundError):
        return LLMError(LLMErrorCode.NO_MODEL_ACCESS, detail)
    if isinstance(exc, anthropic.InternalServerError):
        return LLMError(LLMErrorCode.OVERLOADED, detail)
    if isinstance(exc, anthropic.APIConnectionError | anthropic.APITimeoutError):
        return LLMError(LLMErrorCode.UNAVAILABLE, detail)
    if isinstance(exc, anthropic.APIStatusError):
        return LLMError(LLMErrorCode.UNAVAILABLE, detail)
    return LLMError(LLMErrorCode.BAD_RESPONSE, detail)


def anthropic_provider(settings: Settings) -> ClaudeProvider:
    """Anthropic API: наш ключ в облаке Verdict или ключ клиента (BYOK)."""
    import anthropic

    key = settings.llm_api_key.get_secret_value()
    if not key:
        raise LLMError(LLMErrorCode.NOT_CONFIGURED, "llm_api_key")
    client = anthropic.AsyncAnthropic(
        api_key=key, base_url=settings.llm_base_url or None, timeout=settings.llm_timeout_seconds
    )
    return ClaudeProvider(name="anthropic", model=_model_of(settings), client=client)


def bedrock_provider(settings: Settings) -> ClaudeProvider:
    """AWS Bedrock: ключи берёт сам SDK из окружения или роли машины.

    Своих полей для ключей здесь нет намеренно: у клиента в AWS доступ выдан
    ролью, и хранить копию ключа в нашей базе — лишний секрет без нужды.
    """
    import anthropic

    client = anthropic.AsyncAnthropicBedrock(
        aws_region=settings.llm_region or None,
        timeout=settings.llm_timeout_seconds,
    )
    return ClaudeProvider(name="bedrock", model=_model_of(settings), client=client)


def vertex_provider(settings: Settings) -> ClaudeProvider:
    """Google Vertex AI: доступ — сервисным аккаунтом GCP, как в Bedrock ролью."""
    import anthropic

    client = anthropic.AsyncAnthropicVertex(
        # Пусто — пусть SDK возьмёт регион и проект из окружения GCP сам.
        region=settings.llm_region or NOT_GIVEN,
        project_id=settings.llm_project or NOT_GIVEN,
        timeout=settings.llm_timeout_seconds,
    )
    return ClaudeProvider(name="vertex", model=_model_of(settings), client=client)


def _model_of(settings: Settings) -> str:
    if not settings.llm_model:
        raise LLMError(LLMErrorCode.NOT_CONFIGURED, "llm_model")
    return settings.llm_model


class _NotGiven:
    """Заглушка «параметр не передан»: SDK отличает её от None."""

    def __repr__(self) -> str:  # pragma: no cover — только для отладки
        return "NOT_GIVEN"


def _not_given() -> Any:
    import anthropic

    return getattr(anthropic, "NOT_GIVEN", _NotGiven())


NOT_GIVEN: Any = _not_given()
