from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.llm.models import LLMCall


def add(session: AsyncSession, call: LLMCall) -> None:
    session.add(call)


async def list_recent(
    session: AsyncSession, *, company_id: uuid.UUID | None, limit: int
) -> list[LLMCall]:
    # company_id в фильтре всегда: вызовы без компании — отдельная выборка (None),
    # а не «все подряд».
    stmt = (
        select(LLMCall)
        .where(
            LLMCall.company_id.is_(None) if company_id is None else LLMCall.company_id == company_id
        )
        .order_by(LLMCall.created_at.desc(), LLMCall.id.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def tokens_for_test(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> int:
    """Сколько токенов уже потрачено на тест: по нему считается лимит на тест."""
    stmt = select(func.coalesce(func.sum(LLMCall.input_tokens + LLMCall.output_tokens), 0)).where(
        LLMCall.company_id == company_id, LLMCall.test_id == test_id
    )
    return int((await session.scalar(stmt)) or 0)
