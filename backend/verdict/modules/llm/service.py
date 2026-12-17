"""Публичный интерфейс модуля: вызов модели с записью в журнал.

Модель вызывается только из воркера (tech-spec 3.1): API к ней не ходит.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.modules.llm import repo
from verdict.modules.llm.errors import LLMError
from verdict.modules.llm.models import LLMCall
from verdict.modules.llm.provider import LLMProvider
from verdict.modules.llm.schemas import LLMRequest, LLMResponse

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class CallContext:
    """Зачем и для кого вызов: по этому журнал считает расход и ищет историю."""

    purpose: str
    company_id: uuid.UUID | None = None
    test_id: uuid.UUID | None = None


class LLMClient:
    def __init__(self, provider: LLMProvider, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.provider = provider
        self._sessions = sessions

    async def complete(self, request: LLMRequest, *, context: CallContext) -> LLMResponse:
        started = time.perf_counter()
        try:
            response = await self.provider.complete(request)
        except LLMError as exc:
            await self._record(request, context, started, error=exc)
            raise
        await self._record(request, context, started, response=response)
        return response

    async def _record(
        self,
        request: LLMRequest,
        context: CallContext,
        started: float,
        *,
        response: LLMResponse | None = None,
        error: LLMError | None = None,
    ) -> None:
        duration_ms = round((time.perf_counter() - started) * 1000)
        call = LLMCall(
            company_id=context.company_id,
            test_id=context.test_id,
            purpose=context.purpose,
            provider=self.provider.name,
            model=response.model if response else self.provider.model,
            status="error" if error else "ok",
            error_code=str(error.code) if error else None,
            duration_ms=duration_ms,
            input_tokens=response.usage.input_tokens if response else 0,
            output_tokens=response.usage.output_tokens if response else 0,
            stop_reason=response.stop_reason if response else None,
            tool_calls=[tool.name for tool in response.tool_calls] if response else [],
            request=request.model_dump(mode="json"),
            response=response.model_dump(mode="json") if response else None,
        )
        # Своя короткая транзакция: оплаченный вызов (и отказ провайдера) остаётся
        # в журнале, даже если задача, вызвавшая модель, потом откатится.
        async with self._sessions() as session, session.begin():
            repo.add(session, call)

        # В лог — только метаданные: тексты промптов могут быть длинными и
        # уходят в журнал, а не в stdout и Sentry.
        log.info(
            "llm_call",
            purpose=context.purpose,
            provider=call.provider,
            model=call.model,
            status=call.status,
            error_code=call.error_code,
            duration_ms=duration_ms,
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
            tool_calls=call.tool_calls,
        )


async def recent_calls(
    session: AsyncSession, *, company_id: uuid.UUID | None, limit: int = 50
) -> list[LLMCall]:
    return await repo.list_recent(session, company_id=company_id, limit=limit)
