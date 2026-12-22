"""Ассистент на анализе (S11a): инструкции человека → отклонения от плана.

Модель здесь не считает и не решает: она переводит слова («без первых двух
дней», «без Казахстана») в отклонения из закрытого списка, а код проверяет их
против плана, считает влияние на мощность и держит запуск до подтверждения
аналитика (правило 15.5). Закрытый список — в схеме инструмента и в
`analysis/deviations.py`; что за его пределами, сервис отвергает.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import AppError, NotFoundError
from verdict.modules.analysis import conclusion
from verdict.modules.analysis import service as analysis
from verdict.modules.analysis.models import AnalysisStatus
from verdict.modules.assistant.tools import ToolCallContext
from verdict.modules.catalog import service as catalog
from verdict.modules.llm.schemas import ToolSpec
from verdict.modules.tests.models import Test

DEVIATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "type": {
            "type": "string",
            "enum": ["window", "exclude_segment_values", "outliers", "add_segment", "sql_edit"],
        },
        "instruction": {
            "type": "string",
            "description": "The user's words this deviation comes from, quoted briefly.",
        },
        "drop_first_days": {"type": "integer", "description": "window: days cut at the start."},
        "drop_last_days": {"type": "integer", "description": "window: days cut at the end."},
        "segment": {"type": "string", "description": "exclude_segment_values: segment column."},
        "values": {
            "type": "array",
            "items": {"type": "string"},
            "description": "exclude_segment_values: values to exclude.",
        },
        "metric_id": {
            "type": "string",
            "description": "outliers (optional) and sql_edit: metric id from the comparison plan.",
        },
        "upper_q": {
            "type": "number",
            "description": "outliers: upper quantile to clip at, 0.9–0.9999 (default 0.99).",
        },
        "column": {"type": "string", "description": "add_segment: column of the assignments."},
        "sql": {
            "type": "string",
            "description": "sql_edit: the full metric SQL, one row per unit (unit_id, value or "
            "unit_id, numerator, denominator), with {start} and {end}.",
        },
    },
    "required": ["type"],
}

SET_ANALYSIS_DEVIATIONS = ToolSpec(
    name="set_analysis_deviations",
    description=(
        "Replace the list of deviations from the approved plan for the analysis draft. Pass the "
        "whole list each time: earlier deviations you leave out are removed. Only these types "
        "exist: window (cut days at the start or end of the test), exclude_segment_values, "
        "outliers (clip the top by a quantile), add_segment, sql_edit. Returns the saved list "
        "with the effect on power computed by code, or the reason it was refused."
    ),
    input_schema={
        "type": "object",
        "properties": {"deviations": {"type": "array", "items": DEVIATION_SCHEMA}},
        "required": ["deviations"],
    },
)


async def set_analysis_deviations(
    session: AsyncSession,
    context: ToolCallContext,
    arguments: dict[str, Any],
    *,
    settings: Settings,
) -> str:
    if context.actor_id is None:
        return _text({"refused": "analysis_no_actor"})
    draft = await _draft(session, context)
    if draft is None:
        return _text({"refused": "analysis_no_draft"})
    items = [
        {key: value for key, value in item.items() if value not in (None, "", [])}
        for item in arguments.get("deviations") or []
        if isinstance(item, dict)
    ]
    try:
        # Отказ откатывает только свою точку сохранения: разговор продолжается.
        async with session.begin_nested():
            run = await analysis.set_deviations(
                session,
                settings=settings,
                company_id=context.company_id,
                actor_id=context.actor_id,
                test_id=context.test_id,
                run_id=draft.id,
                items=items,
                by_assistant=True,
            )
    except AppError as error:
        return _text({"refused": error.code, "details": error.details})
    return _text(
        {
            "saved": [
                {key: value for key, value in item.items() if key != "sql_before"}
                for item in run.deviations
            ],
            "note": "Deviations run only after the analyst who approved the plan confirms them.",
        }
    )


async def prompt_state(session: AsyncSession, *, test: Test) -> dict[str, Any]:
    """Что видит модель на анализе: план сравнений, срезы, черновик и ход прогона.

    Ход прогона — то, что нашёл код: шаги с агрегатами и вопросы с фактами.
    Строк данных там нет, поэтому модели это можно; считает по-прежнему код.
    """
    runs = await analysis.list_runs(session, company_id=test.company_id, test_id=test.id)
    draft = next((run for run in runs if run.status == AnalysisStatus.DRAFT), None)
    current = runs[0] if runs else None
    version = await analysis.plan_in_force(session, test=test)
    plan = dict(version.plan or {})
    compared = (version.analysis or {}).get("metrics") or []
    return {
        "comparison_plan": compared,
        "metric_names": await metric_names(session, test=test, compared=compared),
        "plan_segments": plan.get("segment_columns") or [],
        "assignment_table": plan.get("assignment_table"),
        "draft": (
            {
                "source": draft.source,
                "deviations": [
                    {key: value for key, value in item.items() if key != "sql_before"}
                    for item in draft.deviations
                ],
            }
            if draft is not None
            else None
        ),
        # Аналитик вернул вывод с вопросом: на него отвечает повторный анализ.
        "returned_question": (
            question.comment
            if (question := await conclusion.open_question(session, test=test)) is not None
            else None
        ),
        "current_run": _run_state(current)
        if current is not None and current is not draft
        else None,
    }


def _run_state(run: Any) -> dict[str, Any]:
    return {
        "status": run.status,
        "steps": run.steps,
        "questions": [
            {
                "code": question["code"],
                "facts": question.get("facts") or {},
                "answer": question.get("answer"),
            }
            for question in run.questions
        ],
        "deviations": [
            {key: value for key, value in item.items() if key != "sql_before"}
            for item in run.deviations
        ],
    }


async def metric_names(
    session: AsyncSession, *, test: Test, compared: list[dict[str, Any]]
) -> dict[str, str]:
    """Имена метрик плана: объяснять человеку «Конверсия в оплату», а не id."""
    names: dict[str, str] = {}
    for item in compared:
        try:
            metric = await catalog.get_metric(
                session, company_id=test.company_id, metric_id=uuid.UUID(str(item["metric_id"]))
            )
        except NotFoundError:
            continue
        names[str(item["metric_id"])] = metric.name
    return names


def findings_text(run: Any) -> str:
    """Событие конвейера для модели: что нашёл код. Человек его не видит."""
    return (
        "[Verdict event] The analysis run stopped with questions about the data. "
        "Warn the user now, following the rules for data questions.\n"
        + _text(_run_state(run)["questions"])
    )


async def _draft(session: AsyncSession, context: ToolCallContext) -> Any:
    runs = await analysis.list_runs(session, company_id=context.company_id, test_id=context.test_id)
    return next((run for run in runs if run.status == AnalysisStatus.DRAFT), None)


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str)
