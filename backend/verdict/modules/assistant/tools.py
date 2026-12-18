"""Инструменты агента: описание для модели и вызов в воркере (tech-spec 5.2).

Здесь только устройство набора — сами инструменты дизайна приходят шагом 5.
Разделение намеренное: цикл не должен знать, что именно умеет агент, иначе
каждый новый инструмент правил бы цикл.

`ask_user` живёт в цикле, а не здесь: он ничего не делает, он останавливает
разговор, и обрабатывает его `loop.py` (HITL, tech-spec 5.1).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.llm.schemas import ToolSpec

# Имя инструмента вопроса человеку: его цикл перехватывает до вызова.
ASK_USER = "ask_user"

ASK_USER_SPEC = ToolSpec(
    name=ASK_USER,
    description=(
        "Ask the product manager a question and stop until they answer. "
        "Use it when the data model, the metric or the design is unclear: "
        "ask instead of guessing."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "The question, in the user's language."},
            "field": {
                "type": "string",
                "description": "Plan field or required answer the question is about, if any.",
            },
        },
        "required": ["question"],
    },
)


@dataclass(frozen=True, slots=True)
class ToolCallContext:
    """Что инструменту известно о разговоре: чей тест и от чьего имени идёт шаг."""

    company_id: uuid.UUID
    test_id: uuid.UUID
    actor_id: uuid.UUID | None
    locale: str = "ru"


# Инструмент возвращает модели строку: схему, SQL, агрегаты, итог расчёта —
# то, что разрешено разделом 9. Строки данных сюда не попадают по устройству
# самих инструментов (шаг 5), а не по просьбе в промпте.
ToolHandler = Callable[[AsyncSession, ToolCallContext, dict[str, Any]], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class Tool:
    spec: ToolSpec
    handler: ToolHandler

    @property
    def name(self) -> str:
        return self.spec.name


class UnknownToolError(LookupError):
    """Модель назвала инструмент, которого нет: ответ ей — ошибка, не падение."""


class ToolBox:
    """Набор инструментов шага: чем модель может пользоваться прямо сейчас.

    Набор собирается под статус теста и права человека (`update_plan_field`
    только в дизайне, раздел 5), поэтому он аргумент цикла, а не глобальный
    список.
    """

    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or []:
            self.add(tool)

    def add(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool {tool.name} is already in the box")
        self._tools[tool.name] = tool

    @property
    def specs(self) -> list[ToolSpec]:
        """Что видит модель: сам `ask_user` добавляет цикл."""
        return [tool.spec for tool in self._tools.values()]

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    async def run(
        self,
        session: AsyncSession,
        context: ToolCallContext,
        *,
        name: str,
        arguments: dict[str, Any],
    ) -> str:
        tool = self._tools.get(name)
        if tool is None:
            raise UnknownToolError(name)
        return await tool.handler(session, context, arguments)
