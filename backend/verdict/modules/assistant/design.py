"""Инструменты агента дизайна (tech-spec 5.2, ТЗ разделы 8 и 9).

Правило раздела 9 держится здесь, а не в промпте: наружу из инструментов
уходят схема, описания, SQL и агрегаты — и только они. Строки ответа живут в
памяти воркера и не покидают её даже при отказе.

Каждый инструмент ходит в чужой модуль через его `service`, а не в его
таблицы. Поэтому «только видимые таблицы» считает `warehouse`, «что такое
значение метрики» — `catalog`, мощность — `analysis/power`: ассистент не
повторяет ни одного из этих правил у себя.
"""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import ConflictError
from verdict.modules.analysis import power
from verdict.modules.assistant import devtask
from verdict.modules.assistant.tools import Tool, ToolBox, ToolCallContext, ToolHandler
from verdict.modules.catalog import check as catalog_check
from verdict.modules.catalog import contract
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import Metric
from verdict.modules.llm.schemas import ToolSpec
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import Platform, Test, TestStatus
from verdict.modules.tests.schemas import PlanDoc
from verdict.modules.warehouse import runner
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import Connection, Driver, QuerySource

# Сколько строк ответа участвует в агрегатах — считает `catalog`; сюда не
# попадает ни одна из них. Здесь только то, сколько текста уходит в модель.
MAX_TABLES = 10


def build(test: Test, *, settings: Settings) -> ToolBox:
    """Набор под статус: в дизайне план пишут, на проверке — предлагают (R3), после
    одобрения план закрыт, и пишется только задача на разработку (S16)."""
    if TestStatus(test.status) is TestStatus.BACKLOG:
        # Идея: обсудить, стоит ли она теста. Плана и запросов к витрине ещё нет.
        return ToolBox(
            [
                _tool(SEARCH_METRICS, search_metrics),
                _tool(FIND_SIMILAR_TESTS, find_similar_tests),
                _tool(UPDATE_TEST_FORM, update_test_form),
            ]
        )
    if TestStatus(test.status) is TestStatus.APPROVED:
        return ToolBox(
            [
                _tool(GET_SCHEMA, lambda s, c, a: get_schema(s, c, a, settings=settings)),
                _tool(SEARCH_METRICS, search_metrics),
                _tool(devtask.UPDATE_DEV_TASK, devtask.update_dev_task),
            ]
        )
    tools = [
        _tool(GET_SCHEMA, lambda s, c, a: get_schema(s, c, a, settings=settings)),
        _tool(SEARCH_METRICS, search_metrics),
        _tool(SEARCH_EXAMPLES, search_query_examples),
        _tool(FIND_SIMILAR_TESTS, find_similar_tests),
        _tool(PROPOSE_SQL, lambda s, c, a: propose_sql(s, c, a, settings=settings)),
        _tool(RUN_QUERY, lambda s, c, a: run_query(s, c, a, settings=settings)),
        _tool(COMPUTE_POWER, compute_power),
    ]
    if TestStatus(test.status) in tests.DESIGN_STATUSES:
        tools.append(_tool(UPDATE_TEST_FORM, update_test_form))
        tools.append(_tool(UPDATE_PLAN_FIELD, update_plan_field))
    elif TestStatus(test.status) is TestStatus.DESIGN_REVIEW:
        tools.append(_tool(PROPOSE_PLAN_CHANGE, propose_plan_change))
    return ToolBox(tools)


def _tool(spec: ToolSpec, handler: ToolHandler) -> Tool:
    return Tool(spec=spec, handler=handler)


def _text(value: Any) -> str:
    """Ответ инструмента модели: JSON, чтобы границы полей были видны."""
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str)


# --- схема витрины ----------------------------------------------------------------------

GET_SCHEMA = ToolSpec(
    name="get_schema",
    description=(
        "Columns and types of the company's tables. Only tables the company marked visible "
        "are returned; excluded columns are never shown. Ask for a few tables at a time."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "tables": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Table names, 'schema.table' or 'table'.",
            }
        },
        "required": ["tables"],
    },
)


async def get_schema(
    session: AsyncSession,
    context: ToolCallContext,
    arguments: dict[str, Any],
    *,
    settings: Settings,
) -> str:
    connection = await _connection(session, context)
    if connection is None:
        return "There is no active warehouse connection for this company."

    wanted = [str(name) for name in arguments.get("tables", [])][:MAX_TABLES]
    schemas = await warehouse.table_schemas(
        session,
        company_id=context.company_id,
        connection_id=connection.id,
        tables=wanted,
        settings=settings,
    )
    found = {schema.name.lower() for schema in schemas}
    # Таблица, которой нет среди видимых, не «пустая»: модель должна знать, что
    # её скрыли, иначе решит, что таблицы не существует, и выдумает свою.
    missing = [name for name in wanted if name.lower().rpartition(".")[2] not in found]
    return _text(
        {
            "tables": [
                {
                    "table": f"{schema.schema}.{schema.name}".strip("."),
                    "comment": schema.comment,
                    "columns": [
                        {"name": column.name, "type": column.type, "comment": column.comment}
                        for column in schema.columns
                    ],
                }
                for schema in schemas
            ],
            "not_visible": missing,
        }
    )


# --- каталог и библиотека ---------------------------------------------------------------

SEARCH_METRICS = ToolSpec(
    name="search_metrics",
    description=(
        "Search the company's metric catalog by name, alias or definition. "
        "Metrics for a test plan come from here: never invent one. When nothing matches, the "
        "answer is the whole catalog: choose from it."
    ),
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
)


async def search_metrics(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    found = await catalog.search_metrics(
        session, company_id=context.company_id, query=str(arguments.get("query", ""))
    )
    if not found:
        # Синонимов поиск не знает («покупка» и «заказ»), а модель их понимает.
        found = await catalog.search_metrics(session, company_id=context.company_id, query="")
    return _text(
        [
            {
                "id": str(metric.id),
                "name": metric.name,
                "aliases": metric.aliases,
                "definition": metric.definition,
                "unit": metric.unit,
                "metric_type": metric.metric_type,
                "direction": metric.direction,
                "sql": version.sql if version else "",
                "sql_verified": bool(version and version.verified_at),
            }
            for metric, version in found
        ]
    )


SEARCH_EXAMPLES = ToolSpec(
    name="search_query_examples",
    description=(
        "Search the company's library of example queries. Write SQL the way these do: "
        "they show the tables, units and filters this company actually uses."
    ),
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
)


async def search_query_examples(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    found = await catalog.search_examples(
        session, company_id=context.company_id, query=str(arguments.get("query", ""))
    )
    return _text(
        [
            {
                "title": example.title,
                "when_to_use": version.when_to_use if version else "",
                "tables": version.tables if version else [],
                "sql": version.sql if version else "",
                "dialect": version.dialect if version else "",
                "sql_verified": bool(version and version.verified_at),
            }
            for example, version in found
        ]
    )


FIND_SIMILAR_TESTS = ToolSpec(
    name="find_similar_tests",
    description=(
        "Past finished tests of this company with the same primary metric or the same team. "
        "Use them to warn about a repeat and to sanity-check the expected effect. "
        "Never copy their numbers into the plan: only the person may do that."
    ),
    input_schema={"type": "object", "properties": {}},
)


async def find_similar_tests(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    found = await tests.similar_tests(
        session, company_id=context.company_id, test_id=context.test_id
    )
    return _text(
        [
            {
                "name": similar.test.name,
                "status": similar.test.status,
                "change": similar.test.change,
                "hypothesis": similar.test.hypothesis,
                "same_metric": similar.same_metric,
                "same_team": similar.same_team,
                "expected_effect": similar.expected_effect,
                "plan_version": similar.plan_number,
            }
            for similar in found
        ]
    )


# --- запросы к витрине ------------------------------------------------------------------

PROPOSE_SQL = ToolSpec(
    name="propose_sql",
    description=(
        "Check SQL without running it: parsing, visible tables and the cost estimate. "
        "Use it before run_query when the query is new or large."
    ),
    input_schema={
        "type": "object",
        "properties": {"sql": {"type": "string"}},
        "required": ["sql"],
    },
)


async def propose_sql(
    session: AsyncSession,
    context: ToolCallContext,
    arguments: dict[str, Any],
    *,
    settings: Settings,
) -> str:
    verdict = await _plan(session, context, arguments, settings=settings)
    if isinstance(verdict, str):
        return verdict
    return _text(_estimate_of(verdict))


RUN_QUERY = ToolSpec(
    name="run_query",
    description=(
        "Run a SELECT against the company's warehouse and get the shape of the answer and its "
        "aggregates: row count, metric value, null share. Rows of data are never returned. "
        "A metric query returns one row per unit (unit_id and value, or unit_id, numerator "
        "and denominator for a ratio); it is summed up into units, value and std for you. "
        "A query above the company limit waits for a person to confirm it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "sql": {"type": "string"},
            "purpose": {"type": "string", "description": "What this query is for."},
        },
        "required": ["sql"],
    },
)


async def run_query(
    session: AsyncSession,
    context: ToolCallContext,
    arguments: dict[str, Any],
    *,
    settings: Settings,
) -> str:
    verdict = await _plan(session, context, arguments, settings=settings)
    if isinstance(verdict, str):
        return verdict
    if verdict.needs_confirmation:
        # Правило 15.1: дороже лимита — решает человек. Модель об этом узнаёт
        # и должна сказать об этом продакту, а не пытаться обойти.
        return _text(
            {
                "status": "needs_confirmation",
                "run_id": str(verdict.run.id),
                "estimate": _estimate_of(verdict),
            }
        )

    await session.flush()
    executed = await runner.execute(session, run_id=verdict.run.id, settings=settings)
    if executed.result is None:
        return _text(
            {
                "status": "failed",
                "error": executed.run.error_code,
                "detail": executed.run.error_detail[:500],
            }
        )

    metric = await _primary_metric(session, context)
    aggregates = catalog_check.aggregates(metric, executed.result)
    await warehouse.record_aggregates(
        session,
        company_id=context.company_id,
        run_id=executed.run.id,
        aggregates=aggregates,
    )
    # Наружу — форма ответа и агрегаты. Сами строки остаются в памяти воркера
    # и умирают вместе с задачей (ТЗ 9).
    return _text(
        {
            "status": "done",
            "run_id": str(executed.run.id),
            "shape": executed.run.result_shape,
            "aggregates": aggregates,
            "truncated": executed.run.result_truncated,
        }
    )


# --- расчёт и план ----------------------------------------------------------------------

COMPUTE_POWER = ToolSpec(
    name="compute_power",
    description=(
        "Sample size, duration, power and MDE, computed by code. Report the numbers as they "
        "come back: do not recompute or round them. Baseline comes from the warehouse or "
        "from the person."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "baseline_value": {"type": "number", "description": "Current metric value."},
            "baseline_std": {"type": "number", "description": "Standard deviation, for means."},
            "units_per_day": {"type": "number", "description": "Units entering per day."},
            "effect": {"type": "number", "description": "Expected effect, e.g. 0.05 for +5%."},
            "effect_kind": {"type": "string", "enum": ["relative", "absolute"]},
            "variants": {"type": "integer", "description": "Variants including control."},
            "shares": {"type": "array", "items": {"type": "number"}},
        },
        "required": ["baseline_value", "effect"],
    },
)


async def compute_power(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    baseline = power.Baseline(
        value=float(arguments["baseline_value"]),
        std=_optional_float(arguments.get("baseline_std")),
        units_per_day=_optional_float(arguments.get("units_per_day")),
    )
    shares = tuple(float(share) for share in arguments.get("shares", []) or ())
    design = power.Design(
        variants=int(arguments.get("variants", 2) or 2),
        shares=shares,
    )
    estimate = await tests.estimate_for_test(
        session,
        company_id=context.company_id,
        test_id=context.test_id,
        baseline=baseline,
        effect=float(arguments["effect"]),
        effect_kind=power.EffectKind(str(arguments.get("effect_kind", "relative"))),
        design=design,
    )
    return _text(
        {
            "metric_type": estimate.metric_type,
            "sample_per_group": estimate.sample_per_group,
            "sample_total": estimate.sample_total,
            "days": estimate.days,
            "mde_absolute": estimate.mde_absolute,
            "mde_relative": estimate.mde_relative,
            "power": estimate.power,
            "alpha": estimate.alpha,
            "comparisons": estimate.comparisons,
            "alpha_per_comparison": estimate.alpha_per_comparison,
            "shares": list(estimate.shares),
        }
    )


UPDATE_TEST_FORM = ToolSpec(
    name="update_test_form",
    description=(
        "Fill in what the test is about: name, change, hypothesis, audience, platform, desired "
        "start and the primary metric. Send only the fields you know; the rest stay as they are. "
        "primary_metric_id is an id returned by search_metrics."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Short name, up to 60 characters."},
            "change": {"type": "string", "description": "What changes for the user."},
            "hypothesis": {"type": "string", "description": "What we expect and why."},
            "audience": {"type": "string"},
            "platform": {"type": "string", "enum": [platform.value for platform in Platform]},
            "planned_start": {"type": "string", "description": "YYYY-MM-DD"},
            "primary_metric_id": {"type": "string"},
        },
    },
)

FORM_FIELDS = frozenset(UPDATE_TEST_FORM.input_schema["properties"])


async def update_test_form(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    fields = {name: value for name, value in arguments.items() if name in FORM_FIELDS}
    if not fields:
        raise ConflictError("plan_field_required")
    test = await tests.patch_form(
        session,
        company_id=context.company_id,
        actor_id=context.actor_id,
        test_id=context.test_id,
        fields=fields,
    )
    return _text(
        {
            "saved": sorted(fields),
            "missing_form": tests.missing_form(test),
            "missing_for_estimate": await tests.estimate_gaps(session, test=test),
        }
    )


UPDATE_PLAN_FIELD = ToolSpec(
    name="update_plan_field",
    description=(
        "Write a field of the test plan draft, or an answer to a required question. "
        "Every write creates the next plan version. Write what the person said, or a default you "
        "tell them about. Shares and effects are fractions: 8% is 0.08, +5% relative is 0.05. "
        "missing_for_estimate in the answer lists what the estimate still needs."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "field": {
                "type": "string",
                "enum": sorted({*PlanDoc.model_fields, *tests.REQUIRED_ANSWERS}),
            },
            "value": {
                "description": "The value: text, number, boolean or a list.",
                "type": ["string", "number", "boolean", "array", "object", "null"],
            },
        },
        "required": ["field", "value"],
    },
)


def _plain_answer(field: str, value: Any, *, locale: str) -> Any:
    """Ответ в том виде, в каком его читают экран и расчёт.

    Модель пишет варианты списком с описаниями, а «исключений нет» — пустым
    списком: первое не число, второе код счёл бы ответом, которого не дали.
    """
    if not isinstance(value, list):
        return value
    if field == "variants":
        return len(value)
    if field in ("guardrails", "exclusions"):
        return "; ".join(str(item) for item in value) or ("нет" if locale == "ru" else "none")
    return value


async def update_plan_field(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    field = str(arguments.get("field", "")).strip()
    if not field:
        raise ConflictError("plan_field_required")
    value = _plain_answer(field, arguments.get("value"), locale=context.locale)

    # Ответ на обязательный вопрос — не поле плана: по нему проверяется, можно
    # ли отправлять тест на проверку (T3), и живёт он в `answers`.
    is_answer = field in tests.REQUIRED_ANSWERS
    version = await tests.update_plan_fields(
        session,
        company_id=context.company_id,
        actor_id=context.actor_id,
        test_id=context.test_id,
        fields={} if is_answer else {field: value},
        answers={field: value} if is_answer else None,
        baseline_run_id=(
            await _baseline_source(session, context, value) if field == "baseline_value" else None
        ),
    )
    saved: dict[str, Any] = {
        "saved": field,
        "kind": "answer" if is_answer else "plan_field",
        "plan_version": version.number,
        "missing_answers": tests.missing_answers(version),
    }
    try:
        await tests.recompute(session, version=version)
    except ConflictError as error:
        # Поле записано, а чисел пока нет: например, у среднего ещё не спросили
        # разброс. Модель узнаёт, чего не хватает, и спрашивает.
        saved["estimate_error"] = error.code
    else:
        saved["estimate"] = version.estimate or None
    test = await tests.get_test(session, company_id=context.company_id, test_id=context.test_id)
    saved["missing_for_estimate"] = await tests.estimate_gaps(session, test=test)
    return _text(saved)


# Модель округляет число, перенося его из ответа запроса в план.
ROUNDING = 1e-3


async def _baseline_source(
    session: AsyncSession, context: ToolCallContext, value: Any
) -> uuid.UUID | None:
    """Запрос, из которого взято базовое значение.

    Сверяет код, а не модель называет: на проверке аналитик смотрит SQL под этим
    числом, и ссылка обязана быть правдой. Не нашли — значит, число введено
    человеком, и ссылки нет.
    """
    number = _optional_float(value)
    if number is None:
        return None
    runs = await warehouse.done_runs(
        session, company_id=context.company_id, object_type="test", object_id=context.test_id
    )
    for run in runs:
        found = run.result_aggregates.get("value")
        if found is not None and math.isclose(found, number, rel_tol=ROUNDING):
            return run.id
    return None


PROPOSE_PLAN_CHANGE = ToolSpec(
    name="propose_plan_change",
    description=(
        "Show what would change if these plan fields or answers had other values: before and "
        "after, with the estimate recomputed by code. Nothing is saved: the analyst applies it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "changes": {
                "type": "object",
                "description": 'New values by field name, e.g. {"expected_effect": 0.03}.',
            }
        },
        "required": ["changes"],
    },
)


async def propose_plan_change(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    """Предложение правки (R3). Экран берёт отсюда же, что применить."""
    wanted = arguments.get("changes")
    if not isinstance(wanted, dict) or not wanted:
        raise ConflictError("plan_field_required")
    answers = {name: value for name, value in wanted.items() if name in tests.REQUIRED_ANSWERS}
    fields = {name: value for name, value in wanted.items() if name not in answers}
    test = await tests.get_test(session, company_id=context.company_id, test_id=context.test_id)
    base, changes = await tests.preview_edit(session, test=test, fields=fields, answers=answers)
    return _text(
        {
            "status": "proposed",
            "version_id": str(base.id),
            "fields": fields,
            "answers": answers,
            "changes": [
                {
                    "group": change.group.value,
                    "field": change.field,
                    "before": change.before,
                    "after": change.after,
                }
                for change in changes
            ],
        }
    )


# --- общее ------------------------------------------------------------------------------


async def _connection(session: AsyncSession, context: ToolCallContext) -> Connection | None:
    active = await warehouse.list_active_connections(session, context.company_id)
    return active[0] if active else None


async def _primary_metric(session: AsyncSession, context: ToolCallContext) -> Metric | None:
    test = await tests.get_test(session, company_id=context.company_id, test_id=context.test_id)
    if test.primary_metric_id is None:
        return None
    return await catalog.get_metric(
        session, company_id=context.company_id, metric_id=test.primary_metric_id
    )


async def _plan(
    session: AsyncSession,
    context: ToolCallContext,
    arguments: dict[str, Any],
    *,
    settings: Settings,
) -> runner.Verdict | str:
    """Разбор, видимые таблицы и оценка — общий путь `propose_sql` и `run_query`."""
    connection = await _connection(session, context)
    if connection is None:
        return "There is no active warehouse connection for this company."
    sql = str(arguments.get("sql", "")).strip()
    if not sql:
        return "The sql argument is empty."

    # Запрос по договору метрики (строка на единицу) сворачивается в агрегаты
    # обёрткой: модели нужны среднее и разброс, а не первая строка.
    metric = await _primary_metric(session, context)
    wrap = (
        contract.wrapper(metric.metric_type)
        if metric is not None and contract.is_unit_rows(sql, driver=Driver(connection.driver))
        else None
    )
    verdict = await runner.plan(
        session,
        company_id=context.company_id,
        actor_id=context.actor_id,
        connection_id=connection.id,
        sql=sql,
        source=QuerySource.ASSISTANT,
        settings=settings,
        object_type="test",
        object_id=context.test_id,
        wrap=wrap,
    )
    if verdict.run.error_code:
        # Отказ разбора — ответ модели: пусть исправит запрос сама.
        return _text(
            {
                "status": "refused",
                "error": verdict.run.error_code,
                "detail": verdict.run.error_detail[:500],
            }
        )
    return verdict


def _estimate_of(verdict: runner.Verdict) -> dict[str, Any]:
    run = verdict.run
    return {
        "status": "needs_confirmation" if verdict.needs_confirmation else "ok",
        "rows": run.estimate_rows,
        "bytes_scanned": run.estimate_bytes,
        "over_limit": run.over_limit,
        "sql": run.sql,
    }


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
