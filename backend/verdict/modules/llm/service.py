"""Публичный интерфейс модуля: вызов модели с записью в журнал.

Модель вызывается только из воркера (tech-spec 3.1): API к ней не ходит.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.modules.llm import pricing, repo
from verdict.modules.llm.errors import LLMError
from verdict.modules.llm.models import LLMCall
from verdict.modules.llm.provider import LLMProvider
from verdict.modules.llm.schemas import LLMRequest, LLMResponse, Message, ToolSpec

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
        cost = (
            pricing.cost_of(
                model=response.model,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
            )
            if response
            else None
        )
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
            cost_usd=cost.total_usd if cost else None,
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
            cost_usd=call.cost_usd,
            tool_calls=call.tool_calls,
        )


async def tokens_used(session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID) -> int:
    """Расход токенов на тест (настройка `llm_max_tokens_per_test`).

    Считается по журналу, а не по счётчику в тесте: журнал пишется на каждый
    вызов, включая отказы, и его нельзя разойтись с правдой.
    """
    return await repo.tokens_for_test(session, company_id=company_id, test_id=test_id)


async def recent_calls(
    session: AsyncSession, *, company_id: uuid.UUID | None, limit: int = 50
) -> list[LLMCall]:
    return await repo.list_recent(session, company_id=company_id, limit=limit)


@dataclass(frozen=True)
class ModelCheck:
    """Итог кнопки «Проверить модель» (tech-spec 5.4).

    Поддержка инструментов — главное, что проверяется: модель без вызова
    инструментов не сможет вести дизайн, и узнать это надо до первого теста, а
    не посреди разговора с продактом.
    """

    ok: bool
    provider: str
    model: str
    tools_supported: bool
    input_tokens: int
    output_tokens: int
    duration_ms: int
    cost_usd: float | None
    error_code: str = ""
    detail: str = ""


# Инструмент-пустышка: модель должна его вызвать, а не рассуждать о погоде.
_PROBE_TOOL = ToolSpec(
    name="report_ready",
    description="Report that the model is ready. Call this tool with ok=true.",
    input_schema={
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
    },
)
_PROBE_PROMPT = "Call the tool report_ready with ok=true. Do not answer with text."


async def check_model(
    provider: LLMProvider,
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: uuid.UUID | None = None,
) -> ModelCheck:
    """Один тестовый вызов: отвечает ли модель и умеет ли звать инструменты.

    Вызов идёт через тот же `LLMClient`, поэтому попадает в журнал и считается
    в расход: «проверка» — это тоже оплаченный запрос, и прятать его неверно.
    """
    client = LLMClient(provider, sessions)
    started = time.perf_counter()
    try:
        response = await client.complete(
            LLMRequest(
                messages=[Message.user(_PROBE_PROMPT)],
                tools=[_PROBE_TOOL],
                max_tokens=256,
            ),
            context=CallContext(purpose="model_check", company_id=company_id),
        )
    except LLMError as exc:
        return ModelCheck(
            ok=False,
            provider=provider.name,
            model=provider.model,
            tools_supported=False,
            input_tokens=0,
            output_tokens=0,
            duration_ms=round((time.perf_counter() - started) * 1000),
            cost_usd=None,
            error_code=str(exc.code),
            detail=exc.detail,
        )

    cost = pricing.cost_of(
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
    )
    called = [tool.name for tool in response.tool_calls]
    return ModelCheck(
        ok=True,
        provider=provider.name,
        model=response.model,
        tools_supported=_PROBE_TOOL.name in called,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        duration_ms=round((time.perf_counter() - started) * 1000),
        cost_usd=cost.total_usd if cost else None,
    )
