"""Фиктивный провайдер: записанные ответы вместо модели (tech-spec 10, 15).

Прогон одинаковый каждый раз и не стоит денег. Ответы — по порядку из списка
или из файла записи (JSON). Запросы сохраняются в `requests` для проверок.
С `forbidden` провайдер падает, если в запрос попали строки демо-данных.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, model_validator

from verdict.modules.llm.errors import LLMError, LLMErrorCode
from verdict.modules.llm.guard import assert_no_leaks, normalize_forbidden
from verdict.modules.llm.schemas import LLMRequest, LLMResponse, TextBlock, Usage


class FakeProviderExhaustedError(AssertionError):
    """Модель вызвали больше раз, чем записано ответов: поведение изменилось."""


class RecordedStep(BaseModel):
    """Один записанный шаг: ответ модели или отказ провайдера."""

    model_config = ConfigDict(extra="forbid")

    response: LLMResponse | None = None
    error: LLMErrorCode | None = None
    error_detail: str = ""

    @model_validator(mode="after")
    def _exactly_one(self) -> RecordedStep:
        if (self.response is None) == (self.error is None):
            raise ValueError("a recorded step has either response or error")
        return self

    def replay(self) -> LLMResponse | LLMError:
        if self.response is not None:
            return self.response
        assert self.error is not None  # noqa: S101 — гарантирует валидатор выше
        return LLMError(self.error, self.error_detail)


class Recording(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[RecordedStep]


Step = LLMResponse | LLMError


class FakeProvider:
    name = "fake"

    def __init__(
        self,
        steps: Sequence[Step] | None = None,
        *,
        model: str = "fake-model",
        forbidden: Iterable[object] = (),
    ) -> None:
        self._model = model
        # None — режим разработки (LLM_PROVIDER=fake): на всё один ответ-заглушка.
        # Список — режим теста: лишний вызов — ошибка, а не тихая заглушка.
        self._steps: deque[Step] | None = None if steps is None else deque(steps)
        self._forbidden = normalize_forbidden(forbidden)
        self.requests: list[LLMRequest] = []

    @classmethod
    def from_file(
        cls, path: Path, *, model: str = "fake-model", forbidden: Iterable[object] = ()
    ) -> FakeProvider:
        recording = Recording.model_validate_json(path.read_text(encoding="utf-8"))
        return cls([step.replay() for step in recording.steps], model=model, forbidden=forbidden)

    @property
    def model(self) -> str:
        return self._model

    @property
    def remaining(self) -> int:
        return 0 if self._steps is None else len(self._steps)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        assert_no_leaks(request, self._forbidden)
        self.requests.append(request)
        if self._steps is None:
            return LLMResponse(
                model=self._model,
                content=[TextBlock(text="[fake model] Модель не подключена: LLM_PROVIDER=fake.")],
                usage=Usage(),
            )
        if not self._steps:
            raise FakeProviderExhaustedError(
                f"unexpected model call #{len(self.requests)}: no recorded steps left"
            )
        step = self._steps.popleft()
        if isinstance(step, LLMError):
            raise step
        return step
