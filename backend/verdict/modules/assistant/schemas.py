"""Схемы чата с ассистентом (T10, экран S8)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from verdict.modules.tests.models import MessageRole


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class MessageOut(BaseModel):
    """Сообщение переписки. В `context` нет строк данных — только метки (ТЗ 9)."""

    id: uuid.UUID
    role: MessageRole
    text: str
    context: dict[str, Any]
    author_id: uuid.UUID | None
    created_at: datetime


class StartedOut(BaseModel):
    """«Новый тест»: куда вести человека — на экран этого теста."""

    id: uuid.UUID


class ChatOut(BaseModel):
    messages: list[MessageOut]
    # Вопрос, на который ассистент ждёт ответа (HITL): экран подсвечивает поле.
    pending_question: MessageOut | None = None
    tokens_used: int = 0
