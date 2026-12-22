"""Ассистент по отчёту (S12; этап 8, шаг 3): объясняет вывод и считает проверки.

Модель не считает и вывод не меняет. Она объясняет числа анализа и, когда
человек спрашивает «а если…», заказывает проверку `run_check`: тот же
конвейер на свежих данных с вариацией из закрытого списка. Проверка
выполняется прямо в шаге агента (как `run_query` в дизайне), и модель получает
её числа рядом с числами анализа — сравнить и объяснить.

Всё, что видит модель, — агрегаты: эффекты, интервалы, проверки данных, факты
вопросов. Строк и идентификаторов единиц здесь нет (ТЗ 9).
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import AppError
from verdict.modules.analysis import extra, worker
from verdict.modules.analysis.models import AnalysisRun, AnalysisStatus
from verdict.modules.assistant.analysis import DEVIATION_SCHEMA, metric_names
from verdict.modules.assistant.tools import ToolCallContext
from verdict.modules.llm.schemas import ToolSpec
from verdict.modules.tests.models import Test

_PROPERTIES: dict[str, Any] = DEVIATION_SCHEMA["properties"]
# Вариация проверки — отклонение без правки SQL: определение метрики проверка не меняет.
_VARIATION = {
    **DEVIATION_SCHEMA,
    "properties": {
        **{key: value for key, value in _PROPERTIES.items() if key != "sql"},
        "type": {"type": "string", "enum": sorted(extra.CHECK_TYPES)},
    },
}


RUN_CHECK = ToolSpec(
    name="run_check",
    description=(
        "Run a check of the analysis: the same calculation by the plan's method on fresh data, "
        "with the analysis's own deviations plus the variations you pass. Variations: window "
        "(cut days at the start or end), exclude_segment_values, outliers (clip the top by a "
        "quantile), add_segment. The metric SQL cannot be changed in a check. Returns the "
        "check's numbers next to the analysis's numbers. A check never replaces the analysis "
        "and never changes the conclusion."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "request": {
                "type": "string",
                "description": "What the user asked, in their words, briefly.",
            },
            "variations": {"type": "array", "items": _VARIATION},
        },
        "required": ["request", "variations"],
    },
)


async def run_check(
    session: AsyncSession,
    context: ToolCallContext,
    arguments: dict[str, Any],
    *,
    settings: Settings,
) -> str:
    if context.actor_id is None:
        return _text({"refused": "check_no_actor"})
    items = [
        {key: value for key, value in item.items() if value not in (None, "", [])}
        for item in arguments.get("variations") or []
        if isinstance(item, dict)
    ]
    try:
        # Отказ откатывает только свою точку сохранения: разговор продолжается.
        async with session.begin_nested():
            run = await extra.start_check(
                session,
                settings=settings,
                company_id=context.company_id,
                actor_id=context.actor_id,
                test_id=context.test_id,
                variations=items,
                request=str(arguments.get("request") or ""),
            )
    except AppError as error:
        return _text({"refused": error.code, "details": error.details})

    run = await worker.execute(session, run_id=run.id, settings=settings)
    if run.status != AnalysisStatus.DONE:
        return _text({"status": "failed", "error": run.error_code})
    parent = await extra.latest_analysis(
        session, company_id=context.company_id, test_id=context.test_id
    )
    return _text(
        {
            "status": "done",
            "check": check_state(run),
            "analysis": results_state(parent.results) if parent is not None else None,
            "note": (
                "This is a check, not a replacement of the plan's method: the conclusion stays "
                "with the analysis. The check also appears in the report."
            ),
        }
    )


async def prompt_state(session: AsyncSession, *, test: Test) -> dict[str, Any]:
    """Что видит модель по отчёту: результат анализа и проверки, уже сделанные по нему."""
    parent = await extra.latest_analysis(session, company_id=test.company_id, test_id=test.id)
    if parent is None:
        return {"analysis": None}
    checks = await extra.list_checks(
        session, company_id=test.company_id, test_id=test.id, parent_run_id=parent.id
    )
    compared = (parent.results or {}).get("metrics") or []
    return {
        "metric_names": await metric_names(session, test=test, compared=compared),
        "analysis": {
            **results_state(parent.results),
            "deviations": [
                {key: value for key, value in item.items() if key != "sql_before"}
                for item in parent.deviations
            ],
            "questions": [
                {
                    "code": question["code"],
                    "facts": question.get("facts") or {},
                    "answer": question.get("answer"),
                }
                for question in parent.questions
            ],
        },
        "checks": [check_state(run) for run in checks if run.status == AnalysisStatus.DONE],
    }


def results_state(results: dict[str, Any]) -> dict[str, Any]:
    """Числа прогона для модели: эффекты, проверки данных, сегменты, вердикт кода."""
    return {
        "verdict": results.get("verdict"),
        "groups": results.get("groups"),
        "checks": results.get("checks"),
        "data_deviations": results.get("deviations"),
        "metrics": [
            {
                "metric_id": metric["metric_id"],
                "role": metric["role"],
                "metric_type": metric["metric_type"],
                "method": metric["method"],
                "correction": metric.get("correction"),
                "direction": metric.get("direction"),
                "outliers": metric.get("outliers"),
                "comparisons": [
                    {
                        key: row.get(key)
                        for key in (
                            "variant",
                            "n_control",
                            "n_treatment",
                            "control_mean",
                            "treatment_mean",
                            "absolute_diff",
                            "relative_lift",
                            "ci_low",
                            "ci_high",
                            "ci_level",
                            "p_adjusted",
                            "significant",
                            "outcome",
                        )
                    }
                    for row in metric.get("comparisons") or ()
                ],
                "has_daily_dynamics": "cumulative" in (metric.get("dynamics") or {}),
            }
            for metric in results.get("metrics") or ()
        ],
        "segments": results.get("segments"),
    }


def check_state(run: AnalysisRun) -> dict[str, Any]:
    return {
        "request": run.request,
        "variations": extra.variations(run),
        "questions": [question["code"] for question in run.questions],
        **results_state(run.results or {}),
    }


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str)
