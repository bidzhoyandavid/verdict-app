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


def get_provider(settings: Settings, *, scenario: str = "design") -> LLMProvider:
    """Провайдер из настроек; читаются в момент вызова, а не при импорте модуля.

    Импорты внутри функции намеренно: каждый провайдер тянет свой SDK, а в
    прогонах на фиктивном провайдере они не нужны вовсе.
    """
    if settings.llm_provider == "fake":
        from pathlib import Path

        from verdict.modules.llm.fake import FakeProvider

        model = settings.llm_model or "fake-model"
        # Запись проигрывается с начала на каждый шаг агента: шаг — это одно
        # сообщение человека, и сценарий сквозного прогона пишется под него.
        # Каталог записей — по файлу на стадию теста: у дизайна и анализа
        # разные инструменты, и одна запись на оба не годится.
        if settings.llm_recording:
            recording = Path(settings.llm_recording)
            if recording.is_dir():
                recording = recording / f"{scenario}.json"
            return FakeProvider.from_file(recording, model=model)
        return FakeProvider(model=model)

    if settings.llm_provider in {"anthropic", "bedrock", "vertex"}:
        from verdict.modules.llm.providers import claude

        builders = {
            "anthropic": claude.anthropic_provider,
            "bedrock": claude.bedrock_provider,
            "vertex": claude.vertex_provider,
        }
        return builders[settings.llm_provider](settings)

    if settings.llm_provider in {"azure_openai", "openai_compatible"}:
        from verdict.modules.llm.providers import openai_chat

        if settings.llm_provider == "azure_openai":
            return openai_chat.azure_provider(settings)
        return openai_chat.openai_compatible_provider(settings)

    raise LLMError(LLMErrorCode.UNSUPPORTED_PROVIDER, detail=settings.llm_provider)
