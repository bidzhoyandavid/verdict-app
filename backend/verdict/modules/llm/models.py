from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin


class LLMCall(IdMixin, Base):
    """Журнал вызовов модели (tech-spec 5.1): модель, токены, длительность, инструменты.

    request/response хранятся для отладки. В них только то, что вообще можно
    отправлять в модель (ТЗ 9): схемы, SQL, агрегаты, — строк данных нет.
    company_id — внешний ключ на компанию (с этапа 1); test_id получит его на этапе 4
    вместе с таблицей тестов (ADR-0001). company_id пуст у вызовов вне компании
    (проверка модели, eval).
    """

    __tablename__ = "llm_call"

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("company.id"))
    test_id: Mapped[uuid.UUID | None]
    purpose: Mapped[str] = mapped_column(String(50))
    provider: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(50))
    duration_ms: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    stop_reason: Mapped[str | None] = mapped_column(String(20))
    # Оценка стоимости по открытому прайсу (`pricing.py`), а не счёт провайдера:
    # у клиента цены бывают договорные. Пусто — модели нет в таблице цен.
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6))
    tool_calls: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        Index("ix_llm_call_company_created", "company_id", "created_at"),
        Index("ix_llm_call_test", "test_id"),
    )
