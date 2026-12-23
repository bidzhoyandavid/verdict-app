"""Публичный интерфейс ассистента: сообщение человека и шаг агента (T10).

Разделение ролей простое. API принимает сообщение, пишет его в переписку и
ставит задачу — и всё: к модели он не ходит (tech-spec 3.1). Воркер берёт
задачу и крутит цикл (`loop.py`), пока не будет ответа, вопроса или лимита.

Набор инструментов шага собирается здесь (`build_toolbox`): он зависит от
статуса теста, а не от того, что модель захочет позвать. Сами инструменты
дизайна приходят шагом 5 — пока набор пустой, и у модели есть только
`ask_user`, то есть разговор без действий.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.config import Settings, get_settings
from verdict.core.errors import ConflictError, register_messages
from verdict.modules.analysis.models import AnalysisStatus
from verdict.modules.assistant import (
    analysis,
    conversation,
    design,
    devtask,
    loop,
    prompt,
    report,
)
from verdict.modules.assistant.tools import Tool, ToolBox, ToolCallContext
from verdict.modules.catalog import service as catalog
from verdict.modules.llm.provider import get_provider
from verdict.modules.llm.service import LLMClient
from verdict.modules.org import service as org
from verdict.modules.tests import launch, review
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import Message, MessageRole, Test, TestStatus

if TYPE_CHECKING:
    from verdict.modules.analysis.models import AnalysisRun

log = structlog.get_logger(__name__)

register_messages(
    {
        "assistant_not_in_design": {
            "ru": "Ассистент работает в бэклоге, в дизайне, на проверке, в разработке "
            "и на анализе.",
            "en": "The assistant works in the backlog, in design, in review, in development "
            "and in analysis.",
        },
    }
)


# Где ассистент принимает инструкции анализа (S11a).
ANALYSIS_STATUSES = frozenset({TestStatus.ANALYSIS, TestStatus.CONCLUSION_RETURNED})
# Отчёт на проверке вывода (S12): объяснения и проверки по просьбе.
REPORT_STATUSES = frozenset({TestStatus.CONCLUSION_REVIEW})


@dataclass(frozen=True, slots=True)
class StepRequest:
    """Что нужно шагу: чей тест и от чьего имени он идёт."""

    company_id: uuid.UUID
    test_id: uuid.UUID
    actor_id: uuid.UUID | None = None
    locale: str = "ru"


async def send_message(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    text: str,
) -> uuid.UUID:
    """Сообщение человека в чат теста (T10). Шаг агента ставится задачей после commit.

    Ответ на вопрос ассистента отличается от обычной реплики только ссылкой на
    вызов `ask_user`: цикл по ней соберёт результат инструмента и продолжит
    разговор с того же места.
    """
    test = await tests.get_test(session, company_id=company_id, test_id=test_id)
    await _require_speaker(session, test=test, actor_id=actor_id)

    history = await tests.list_messages(session, company_id=company_id, test_id=test_id)
    question = conversation.pending_question(history)
    context = {"tool_use_id": str(question.context.get("tool_use_id", ""))} if question else {}
    message = await tests.add_message(
        session,
        company_id=company_id,
        test_id=test_id,
        role=MessageRole.USER,
        text=text,
        context=context,
        author_id=actor_id,
    )
    return message.id


async def start(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    team_id: uuid.UUID,
    story: str,
) -> Test:
    """«Новый тест»: рассказ продакта становится тестом в дизайне и первой репликой."""
    test = await tests.start_from_story(
        session, company_id=company_id, actor_id=actor_id, team_id=team_id, story=story
    )
    await send_message(
        session, company_id=company_id, test_id=test.id, actor_id=actor_id, text=story
    )
    return test


async def advance(
    session: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    *,
    request: StepRequest,
    settings: Settings | None = None,
    client: LLMClient | None = None,
    toolbox: ToolBox | None = None,
) -> loop.RunResult:
    """Шаг агента в воркере: собрать разговор, покрутить цикл, записать итог.

    `client` и `toolbox` передаются в тестах и эталонных диалогах; в бою
    провайдер берётся из настроек, набор — из статуса теста.
    """
    config = settings or get_settings()
    test = await tests.get_test(session, company_id=request.company_id, test_id=request.test_id)
    # Ещё раз, уже в воркере: пока задача ждала очереди, тест могли отправить,
    # вернуть или одобрить, и собеседник сменился.
    await _require_speaker(session, test=test, actor_id=request.actor_id or test.author_id)

    history = await tests.list_messages(
        session, company_id=request.company_id, test_id=request.test_id
    )
    system = await build_prompt(session, test=test, locale=request.locale)
    result = await loop.run(
        session,
        client=client
        or LLMClient(get_provider(config, scenario=_scenario(test, history)), sessions),
        toolbox=toolbox if toolbox is not None else build_toolbox(test, settings=config),
        context=ToolCallContext(
            company_id=request.company_id,
            test_id=request.test_id,
            actor_id=request.actor_id or test.author_id,
            locale=request.locale,
        ),
        system=system,
        history=conversation.to_llm(history),
        limits=loop.Limits.from_settings(config),
    )
    log.info(
        "assistant_step",
        test_id=str(request.test_id),
        outcome=result.outcome,
        steps=result.steps,
        tools=result.tool_calls,
    )
    return result


def build_toolbox(test: Test, *, settings: Settings) -> ToolBox:
    """Инструменты, разрешённые в нынешнем статусе теста (tech-spec 5.2).

    Набор зависит от статуса, а не от желания модели: в дизайне план пишет
    `update_plan_field`, на проверке он только предлагается
    (`propose_plan_change`), а применяет правку аналитик.
    """
    if TestStatus(test.status) in REPORT_STATUSES:
        # По отчёту — проверки из закрытого списка и схема витрины (для среза).
        return ToolBox(
            [
                Tool(
                    spec=design.GET_SCHEMA,
                    handler=lambda s, c, a: design.get_schema(s, c, a, settings=settings),
                ),
                Tool(
                    spec=report.RUN_CHECK,
                    handler=lambda s, c, a: report.run_check(s, c, a, settings=settings),
                ),
            ]
        )
    if TestStatus(test.status) in ANALYSIS_STATUSES:
        # На анализе — только перевод инструкций в отклонения и схема витрины.
        return ToolBox(
            [
                Tool(
                    spec=design.GET_SCHEMA,
                    handler=lambda s, c, a: design.get_schema(s, c, a, settings=settings),
                ),
                Tool(
                    spec=analysis.SET_ANALYSIS_DEVIATIONS,
                    handler=lambda s, c, a: analysis.set_analysis_deviations(
                        s, c, a, settings=settings
                    ),
                ),
            ]
        )
    return design.build(test, settings=settings)


async def build_prompt(session: AsyncSession, *, test: Test, locale: str) -> str:
    """Системный промпт шага: контекст компании, тест и нынешний черновик плана."""
    company = await org.get_company(session, test.company_id)
    latest = await tests.current_plan(session, test=test)
    return prompt.build(
        locale=locale,
        test={
            "code": test.code,
            "name": test.name,
            "change": test.change,
            "hypothesis": test.hypothesis,
            "audience": test.audience,
            "platform": test.platform,
            "planned_start": test.planned_start,
            "primary_metric": await _metric_ref(session, test=test),
        },
        # Пустые разделы контекста модели ничего не говорят, а место занимают.
        company_context=(
            {name: text for name, text in company.context.items() if text} if company else None
        ),
        stage=_stage(test),
        gaps=(
            prompt.Gaps(
                form=tests.missing_form(test),
                estimate=await tests.estimate_gaps(session, test=test),
            )
            if TestStatus(test.status) in tests.DESIGN_STATUSES
            else None
        ),
        required_answers=tests.REQUIRED_ANSWERS,
        missing_answers=tests.missing_answers(latest),
        plan=dict(latest.plan) if latest and latest.plan else None,
        review=(
            prompt.ReviewState(answers=dict(latest.answers), estimate=dict(latest.estimate))
            if latest and TestStatus(test.status) is TestStatus.DESIGN_REVIEW
            else None
        ),
        dev_task=(
            await devtask.prompt_state(session, test=test, plan=latest)
            if latest and TestStatus(test.status) is TestStatus.APPROVED
            else None
        ),
        analysis=(
            await analysis.prompt_state(session, test=test)
            if TestStatus(test.status) in ANALYSIS_STATUSES
            else None
        ),
        report=(
            await report.prompt_state(session, test=test)
            if TestStatus(test.status) in REPORT_STATUSES
            else None
        ),
    )


def _stage(test: Test) -> prompt.Stage | None:
    if TestStatus(test.status) is TestStatus.BACKLOG:
        return prompt.Stage.BACKLOG
    if TestStatus(test.status) in tests.DESIGN_STATUSES:
        return prompt.Stage.DESIGN
    return None


async def _metric_ref(session: AsyncSession, *, test: Test) -> dict[str, str] | None:
    if test.primary_metric_id is None:
        return None
    metric = await catalog.get_metric(
        session, company_id=test.company_id, metric_id=test.primary_metric_id
    )
    return {"id": str(metric.id), "name": metric.name, "type": metric.metric_type}


async def _require_speaker(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID | None
) -> None:
    """С кем ассистент говорит: в дизайне — автор, на проверке — взявший её (R3),
    после одобрения — кто может ставить задачу на разработку (S16)."""
    status = TestStatus(test.status)
    if status in tests.DESIGN_STATUSES or status is TestStatus.BACKLOG:
        tests.require_author(test, actor_id)
        tests.require_not_rejected(test)
    elif status is TestStatus.DESIGN_REVIEW and actor_id is not None:
        await review.require_reviewer(session, test=test, actor_id=actor_id)
    elif status is TestStatus.APPROVED and actor_id is not None:
        await launch.require_manager(session, test=test, actor_id=actor_id)
    elif status in REPORT_STATUSES and actor_id is not None:
        # Спросить про отчёт может каждый, кто видит тест: проверка вывода не меняет.
        return
    elif status in ANALYSIS_STATUSES and actor_id is not None:
        # Инструкции даёт любой, кто запускает анализ (все роли, раздел 16);
        # выполнятся они только после подтверждения подписавшего (15.5).
        return
    else:
        raise ConflictError("assistant_not_in_design")


def _scenario(test: Test, history: Sequence[Message]) -> str:
    """Стадия разговора для записанной модели (`LLM_RECORDING` — каталог)."""
    if history and MessageRole(history[-1].role) is MessageRole.EVENT:
        return "findings"
    if TestStatus(test.status) in REPORT_STATUSES:
        return "report"
    if TestStatus(test.status) is TestStatus.BACKLOG:
        return "backlog"
    return "analysis" if TestStatus(test.status) in ANALYSIS_STATUSES else "design"


async def analysis_findings(session: AsyncSession, *, run: AnalysisRun) -> StepRequest | None:
    """Конвейер нашёл расхождения данных с планом — агент должен предупредить.

    Предупреждает модель, а находит код: в переписку кладётся событие с
    фактами (агрегаты, без строк), и шаг агента ставит задача после commit.
    Говорит агент на языке автора теста: вопрос в первую очередь к нему.
    """
    if run.status != AnalysisStatus.WAITING_ANSWER or not run.questions:
        return None
    test = await tests.get_test(session, company_id=run.company_id, test_id=run.test_id)
    if TestStatus(test.status) not in ANALYSIS_STATUSES:
        return None
    await tests.add_message(
        session,
        company_id=run.company_id,
        test_id=run.test_id,
        role=MessageRole.EVENT,
        text=analysis.findings_text(run),
        context={"event": "analysis_questions", "run_id": str(run.id)},
        author_id=None,
    )
    author = (
        await org.get_user(session, company_id=run.company_id, user_id=test.author_id)
        if test.author_id
        else None
    )
    return StepRequest(
        company_id=run.company_id,
        test_id=run.test_id,
        actor_id=None,
        locale=author.locale if author else "ru",
    )
