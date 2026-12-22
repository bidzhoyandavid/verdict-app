"""«Проверить назначения» (этап 7, шаг 3; S8/S9).

Назначения — поле плана: таблица, колонки единицы и варианта, ключ теста,
контрольное значение. Анализ соединит их с SQL метрики по единице, и узнать,
что колонки перепутаны, лучше на дизайне, чем в день анализа.

Запрос собирает код из полей плана, а не пишет человек: имена — только простые
идентификаторы (`schemas.PlanDoc`), ключ теста — параметром, а не текстом SQL.
Путь тот же, что у любого запроса к хранилищу (правило 15.1): разбор, видимость
таблиц, оценка, лимит, журнал; выполняет воркер.

Наружу — агрегаты: сколько единиц в каждом варианте, сколько единиц попало в
несколько вариантов, сколько значений у сегментов, когда начались назначения.
Сами единицы не покидают воркер. Выводы («контроля нет», «вариантов не столько,
сколько в плане») делает код по этим числам.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError, register_messages
from verdict.modules.tests import baseline, repo, review, service
from verdict.modules.tests.models import Test, TestStatus
from verdict.modules.warehouse import runner, template
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.adapters import QueryResult
from verdict.modules.warehouse.models import QueryRun, QuerySource, QueryStatus

register_messages(
    {
        "assignments_incomplete": {
            "ru": "Укажите таблицу назначений, колонки единицы и варианта и контрольное значение.",
            "en": "Give the assignment table, the unit and variant columns and the control value.",
        },
        "assignments_need_key": {
            "ru": "Указана колонка теста, но нет ключа теста: укажите оба или ни одного.",
            "en": "The experiment column is set without the experiment key: give both or neither.",
        },
    }
)

OBJECT_TYPE = "test"
# Больше вариантов в тесте не бывает (`PlanDoc.variants` ≤ 10); с запасом — чтобы
# увидеть, что колонка варианта перепутана, а не обрезать ответ молча.
MAX_VARIANTS = 50
REQUIRED = (
    "assignment_table",
    "assignment_unit_column",
    "assignment_variant_column",
    "control_variant",
)


class Finding:
    """Что код увидел в агрегатах. Коды, а не фразы: текст — дело экрана."""

    NO_ASSIGNMENTS = "no_assignments"
    CONTROL_MISSING = "control_missing"
    VARIANTS_MISMATCH = "variants_mismatch"
    TOO_MANY_VARIANTS = "too_many_variants"
    UNITS_IN_SEVERAL_VARIANTS = "units_in_several_variants"


def missing(plan: dict[str, Any]) -> list[str]:
    """Каких полей назначений не хватает анализу. Пусто — анализ знает, где группы."""
    absent = [name for name in REQUIRED if not plan.get(name)]
    if plan.get("assignment_experiment_column") and not plan.get("experiment_key"):
        absent.append("experiment_key")
    return absent


def build_sql(plan: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Запрос проверки и значения его параметров.

    Внутренние имена — с префиксом `v_`: в ClickHouse псевдоним виден во всём
    запросе, и `min(variant) AS variant` подменил бы колонку в `count(DISTINCT)`.
    Единица в нескольких вариантах относится к наименьшему из них, а счётчик
    `crossed` показывает, сколько таких.
    """
    absent = missing(plan)
    if absent:
        code = "assignments_need_key" if absent == ["experiment_key"] else "assignments_incomplete"
        raise ConflictError(code, {"missing": absent})

    unit, variant = plan["assignment_unit_column"], plan["assignment_variant_column"]
    segments: list[str] = list(plan.get("segment_columns") or ())
    time_column = plan.get("assignment_time_column") or ""

    inner = [
        f"{unit} AS v_unit",
        f"min({variant}) AS v_variant",
        f"count(DISTINCT {variant}) AS v_seen",
    ]
    outer = [
        "v_variant AS variant",
        "count(*) AS units",
        "sum(CASE WHEN v_seen > 1 THEN 1 ELSE 0 END) AS crossed",
    ]
    for index, column in enumerate(segments):
        inner.append(f"min({column}) AS v_segment_{index}")
        outer.append(f"count(DISTINCT v_segment_{index}) AS segment_{index}")
    if time_column:
        inner.append(f"min({time_column}) AS v_first")
        outer += ["min(v_first) AS first_at", "max(v_first) AS last_at"]

    values: dict[str, Any] = {}
    where = ""
    if plan.get("assignment_experiment_column"):
        where = f"\nWHERE {plan['assignment_experiment_column']} = {{experiment}}"
        values["experiment"] = plan["experiment_key"]
    sql = (
        f"SELECT {', '.join(outer)}\n"
        f"FROM (\nSELECT {', '.join(inner)}\nFROM {plan['assignment_table']}{where}\n"
        f"GROUP BY {unit}\n) AS verdict_assignment\n"
        f"GROUP BY v_variant\nORDER BY v_variant\nLIMIT {MAX_VARIANTS + 1}"
    )
    return sql, values


async def start(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    settings: Settings,
) -> runner.Verdict:
    """Собрать запрос по последней версии плана, разобрать и оценить. Выполнит воркер."""
    test = await service.get_test(session, company_id=company_id, test_id=test_id)
    await require_checker(session, test=test, actor_id=actor_id)
    version = await repo.latest_plan_version(session, company_id=company_id, test_id=test_id)
    sql, values = build_sql(dict(version.plan or {}) if version else {})
    return await runner.plan(
        session,
        company_id=company_id,
        actor_id=actor_id,
        connection_id=await baseline.connection_for(session, test=test),
        sql=sql,
        source=QuerySource.ASSIGNMENT_CHECK,
        settings=settings,
        values=values,
        object_type=OBJECT_TYPE,
        object_id=test.id,
    )


async def require_checker(session: AsyncSession, *, test: Test, actor_id: uuid.UUID) -> None:
    """Проверяет тот, кто сейчас отвечает за план: автор на дизайне, взявший — на проверке."""
    if TestStatus(test.status) in service.DESIGN_STATUSES:
        service.require_author(test, actor_id)
        return
    await review.require_reviewer(session, test=test, actor_id=actor_id)


async def finish(session: AsyncSession, *, run_id: uuid.UUID, settings: Settings) -> QueryStatus:
    """Выполнить в воркере и записать агрегаты с выводами: строки наружу не уходят."""
    executed = await runner.execute(session, run_id=run_id, settings=settings)
    run = executed.run
    if executed.result is None or run.object_id is None:
        return QueryStatus(run.status)
    version = await repo.latest_plan_version(
        session, company_id=run.company_id, test_id=run.object_id
    )
    await warehouse.record_aggregates(
        session,
        company_id=run.company_id,
        run_id=run.id,
        aggregates=summarize(executed.result, plan=dict(version.plan or {}) if version else {}),
    )
    return QueryStatus(run.status)


def summarize(result: QueryResult, *, plan: dict[str, Any]) -> dict[str, Any]:
    """Агрегаты по вариантам и выводы кода. Значения варианта — метки групп, не люди."""
    columns = {name.lower(): index for index, name in enumerate(result.columns)}

    def cell(row: tuple[Any, ...], name: str) -> Any:
        index = columns.get(name)
        return row[index] if index is not None else None

    segments: list[str] = list(plan.get("segment_columns") or ())
    variants = [
        {
            "variant": str(cell(row, "variant")),
            "units": int(cell(row, "units") or 0),
            "crossed": int(cell(row, "crossed") or 0),
        }
        for row in result.rows[:MAX_VARIANTS]
    ]
    found: dict[str, Any] = {
        "variants": variants,
        "units": sum(item["units"] for item in variants),
        "crossed": sum(item["crossed"] for item in variants),
        # Сколько значений у сегмента: больше всего — в самом пёстром варианте.
        "segments": {
            column: max((int(cell(row, f"segment_{index}") or 0) for row in result.rows), default=0)
            for index, column in enumerate(segments)
        },
    }
    if plan.get("assignment_time_column") and result.rows:
        firsts = [cell(row, "first_at") for row in result.rows if cell(row, "first_at")]
        lasts = [cell(row, "last_at") for row in result.rows if cell(row, "last_at")]
        found["first_at"] = str(min(firsts)) if firsts else None
        found["last_at"] = str(max(lasts)) if lasts else None
    found["findings"] = findings(found, plan=plan, more=len(result.rows) > MAX_VARIANTS)
    return found


def findings(found: dict[str, Any], *, plan: dict[str, Any], more: bool) -> list[str]:
    if not found["variants"]:
        # До запуска назначений нет — это не ошибка: колонки всё равно проверены.
        return [Finding.NO_ASSIGNMENTS]
    codes: list[str] = []
    labels = {item["variant"] for item in found["variants"]}
    if more:
        codes.append(Finding.TOO_MANY_VARIANTS)
    if str(plan.get("control_variant")) not in labels:
        codes.append(Finding.CONTROL_MISSING)
    expected = plan.get("variants") or 2
    if not more and len(labels) != int(expected):
        codes.append(Finding.VARIANTS_MISMATCH)
    if found["crossed"]:
        codes.append(Finding.UNITS_IN_SEVERAL_VARIANTS)
    return codes


async def current_findings(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, plan: dict[str, Any]
) -> tuple[str, ...] | None:
    """Выводы последней удачной проверки именно этих полей; `None` — такой не было.

    «Этих полей» — тот же собранный запрос и тот же ключ теста: поменяли колонку
    после проверки — проверка уже не про этот план. Выводы пересчитываются по
    сохранённым числам: контрольное значение и число вариантов в запрос не
    входят, и их правка новой проверки не требует.
    """
    if missing(plan):
        return None
    sql, values = build_sql(plan)
    for run in await list_runs(session, company_id=company_id, test_id=test_id):
        if run.status != QueryStatus.DONE or run.sql_template != sql:
            continue
        if template.decode(run.params).get("experiment") != values.get("experiment"):
            continue
        found = run.result_aggregates or {}
        if "variants" not in found:
            continue
        more = "too_many_variants" in found.get("findings", [])
        return tuple(findings(found, plan=plan, more=more))
    return None


async def get_run(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, run_id: uuid.UUID
) -> QueryRun:
    """Проверка назначений этого теста. Чужой или другой запрос — «не найдено»."""
    run = await runner.get_run(session, company_id=company_id, run_id=run_id)
    if (
        run.object_type != OBJECT_TYPE
        or run.object_id != test_id
        or run.source != QuerySource.ASSIGNMENT_CHECK
    ):
        raise NotFoundError()
    return run


async def list_runs(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[QueryRun]:
    return await warehouse.object_runs(
        session,
        company_id=company_id,
        object_type=OBJECT_TYPE,
        object_id=test_id,
        source=QuerySource.ASSIGNMENT_CHECK,
    )


async def confirm(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> QueryRun:
    """Согласие на дорогой запрос (15.1): право роли, как у базовых значений."""
    await get_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    return await runner.confirm(
        session, company_id=company_id, confirmed_by=actor_id, run_id=run_id
    )


async def refuse(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> QueryRun:
    await get_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    return await runner.refuse(session, company_id=company_id, actor_id=actor_id, run_id=run_id)
