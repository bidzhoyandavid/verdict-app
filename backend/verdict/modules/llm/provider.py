"""Интерфейс провайдера модели и выбор по настройкам (tech-spec 5.4)."""

from __future__ import annotations

from typing import Protocol

from verdict.config import Settings
from verdict.modules.llm.errors import LLMError, LLMErrorCode
from verdict.modules.llm.schemas import LLMRequest, LLMResponse


class LLMProvider(Protocol):
    """Один вызов модели. Ошибки API провайдер переводит в `LLMError`."""

    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    async def complete(self, request: LLMRequest) -> LLMResponse: ...


def get_provider(settings: Settings) -> LLMProvider:
    """Провайдер из настроек; читаются в момент вызова, а не при импорте модуля."""
    # Импорт внутри: настоящие провайдеры потянут SDK, которые не нужны тестам.
    if settings.llm_provider == "fake":
        from verdict.modules.llm.fake import FakeProvider

        return FakeProvider(model=settings.llm_model or "fake-model")
    # Anthropic, Bedrock, Vertex, Azure OpenAI, OpenAI-совместимые — этап 4.
    raise LLMError(LLMErrorCode.UNSUPPORTED_PROVIDER, detail=settings.llm_provider)
