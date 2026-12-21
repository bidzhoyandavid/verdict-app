"""Проверка SQL каталога на данных и отметка «проверено» (этап 3, шаг 3).

Проверка идёт через исполнитель запросов этапа 2 (`warehouse/runner.py`), а не
мимо него: guard, оценка, лимит компании, подтверждение человека и журнал —
те же, что у любого запроса к хранилищу клиента (правило 15.1).

Каталог добавляет к этому пути три вещи:

1. **Ссылку на версию** в журнале (`object_type`, `object_id`): без неё нельзя
   сказать, какую версию проверяли, а «отметить проверенным» обязано
   опираться на удачную проверку именно этой версии (правило 15.2).
2. **Агрегаты ответа** (раздел 14): число единиц, значение метрики, доля
   пропусков. Считает их код, не модель, и считает здесь — `warehouse` не
   знает, что такое «значение метрики». Строки ответа живут только в памяти
   воркера: в журнал уходят числа.
3. **Короткий период по умолчанию** — семь дней назад от сегодня. Проверяется
   SQL, а не считается метрика: месяц данных стоит денег и ничего не добавляет
   к ответу «запрос работает».

«Отметить проверенным» — только аналитик (раздел 16) и только после удачной
проверки: иначе это кнопка доверия к себе, а не к данным. Право проверяет
вызывающий, сервис роли не сравнивает.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import ConflictError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.catalog import contract
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import Metric, MetricType, MetricVersion, QueryExampleVersion
from verdict.modules.warehouse import runner
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.adapters import QueryResult
from verdict.modules.warehouse.models import QuerySource, QueryStatus
from verdict.modules.warehouse.template import PARAMS

register_messages(
    {
        "check_needs_connection": {
            "ru": "Чтобы проверить SQL на данных, выберите подключение.",
            "en": "Choose a connection to check the SQL against data.",
        },
        "version_not_checked": {
            "ru": "Сначала проверьте эту версию на данных.",
            "en": "Check this version against data first.",
        },
        "version_already_verified": {
            "ru": "Эта версия уже отмечена проверенной.",
            "en": "This version is already marked as verified.",
        },
        "check_needs_experiment": {
            "ru": "Запрос ждёт идентификатор теста: укажите его для проверки.",
            "en": "The query expects a test id: give one for the check.",
        },
        "check_needs_exposure": {
            "ru": "Запрос ждёт таблицу назначений: укажите её для проверки.",
            "en": "The query expects an exposure table: give one for the check.",
        },
    }
)

METRIC_VERSION = "metric_version"
EXAMPLE_VERSION = "query_example_version"

# Период проверки по умолчанию: проверяем SQL, а не считаем метрику.
DEFAULT_PERIOD_DAYS = 7


@dataclass(frozen=True, slots=True)
class CheckRequest:
    """Чем проверять: период и значения параметров шаблона (S4b-2, S5b)."""

    start: datetime | None = None
    end: datetime | None = None
    experiment: str = ""
    exposure: str = ""

    def values(self, used: tuple[str, ...]) -> dict[str, Any]:
        """Значения для тех параметров, которых запрос действительно ждёт."""
        end = self.end or datetime.now(UTC)
        start = self.start or end - timedelta(days=DEFAULT_PERIOD_DAYS)
        chosen: dict[str, Any] = {}
        for name in used:
            if name not in PARAMS:  # пойман разбором раньше; здесь — страховка
                continue
            if name == "start":
                chosen["start"] = start
            elif name == "end":
                chosen["end"] = end
            elif name == "experiment":
                if not self.experiment:
                    raise ConflictError("check_needs_experiment")
                chosen["experiment"] = self.experiment
            elif name == "exposure":
                if not self.exposure:
                    raise ConflictError("check_needs_exposure")
                chosen["exposure"] = self.exposure
        return chosen


async def check_metric_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    version_id: uuid.UUID,
    request: CheckRequest,
    settings: Settings,
) -> runner.Verdict:
    """Шаг 1 проверки (S4b-2): разбор, оценка и решение о лимите.

    Выполнение — в воркере, как у любого запроса к хранилищу клиента.
    """
    version = await catalog.get_metric_version(
        session, company_id=company_id, version_id=version_id
    )
    if version.connection_id is None:
        # Особое состояние S4: SQL написать можно и без подключения.
        raise ConflictError("check_needs_connection")
    metric = await catalog.get_metric(session, company_id=company_id, metric_id=version.metric_id)
    return await runner.plan(
        session,
        company_id=company_id,
        actor_id=actor_id,
        connection_id=version.connection_id,
        sql=version.sql,
        source=QuerySource.METRIC_CHECK,
        settings=settings,
        values=request.values(tuple(version.params)),
        object_type=METRIC_VERSION,
        object_id=version.id,
        wrap=contract.wrapper(metric.metric_type),
    )


async def check_example_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    version_id: uuid.UUID,
    request: CheckRequest,
    settings: Settings,
) -> runner.Verdict:
    """То же для примера запроса (S5b). Подключение у примера обязательно."""
    version = await catalog.get_example_version(
        session, company_id=company_id, version_id=version_id
    )
    example = await catalog.get_example(
        session, company_id=company_id, example_id=version.example_id
    )
    return await runner.plan(
        session,
        company_id=company_id,
        actor_id=actor_id,
        connection_id=example.connection_id,
        sql=version.sql,
        source=QuerySource.METRIC_CHECK,
        settings=settings,
        values=request.values(tuple(version.params)),
        object_type=EXAMPLE_VERSION,
        object_id=version.id,
    )


def aggregates(metric: Metric | None, result: QueryResult) -> dict[str, Any]:
    """Агрегаты ответа: числа, по которым видно, что запрос считает (раздел 14).

    SQL метрики приходит сюда уже свёрнутым обёрткой (`contract.wrap`): одна
    строка, `units` — число единиц, `value` и `std` — среднее и разброс на
    единицу, у отношения — суммы, дисперсии и ковариация. Чего нет, то не
    считается: выдумывать значение по первой попавшейся числовой колонке
    опаснее, чем не показать его вовсе. Тот же разбор читает и произвольный
    запрос ассистента — его первую строку.

    Доля пропусков: у метрики — доля единиц без значения (`filled`), иначе — по
    всем ячейкам ответа. Пустая колонка — это чаще всего неверный join, и она
    видна до того, как метрика попадёт в тест.
    """
    columns = {name.lower(): index for index, name in enumerate(result.columns)}
    first = result.rows[0] if result.rows else ()

    def cell(name: str) -> float | int | None:
        index = columns.get(name)
        return _number(first[index]) if index is not None and index < len(first) else None

    cells = [item for row in result.rows for item in row]
    nulls = sum(1 for item in cells if item is None)
    found: dict[str, Any] = {
        "rows": len(result.rows),
        "null_share": round(nulls / len(cells), 4) if cells else 0.0,
    }
    for name in ("units", "value", "std", "numerator", "denominator"):
        number = cell(name)
        if number is not None:
            found[name] = number

    units, filled = cell("units"), cell("filled")
    if units and filled is not None:
        found["null_share"] = round(1 - filled / units, 4)

    if metric is not None:
        found["metric_type"] = metric.metric_type
        if metric.metric_type == MetricType.RATIO:
            found.update(_ratio(found, cell))
    return found


def _ratio(found: dict[str, Any], cell: Any) -> dict[str, Any]:
    """Отношение и его разброс на единицу по дельта-методу.

    Линеаризация L = числитель − R·знаменатель: Var(L) = Var(n) − 2R·Cov + R²·Var(d),
    а разброс отношения на единицу — √Var(L), делённый на средний знаменатель.
    Им же предрасчёт считает выборку, как для среднего.
    """
    numerator, denominator, units = (
        found.get("numerator"),
        found.get("denominator"),
        found.get("units"),
    )
    if numerator is None or not denominator:
        return {}
    ratio = numerator / denominator
    extra: dict[str, Any] = {"value": ratio}
    var_n, var_d, cov = cell("numerator_var"), cell("denominator_var"), cell("covariance")
    if units and var_n is not None and var_d is not None and cov is not None:
        linear = max(var_n - 2 * ratio * cov + ratio**2 * var_d, 0.0)
        # Без округления: малый разброс иначе теряет значащие цифры, а с ним — выборка.
        extra["std"] = math.sqrt(linear) / (denominator / units)
    return extra


def _number(value: Any) -> float | int | None:
    """Число как число: Decimal из PostgreSQL не переживёт JSONB как есть."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def verify_metric_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    version_id: uuid.UUID,
) -> MetricVersion:
    """«Отметить SQL проверенным» (S4b-2, раздел 16: только аналитик).

    Подпись ставится на версию, у которой есть удачная проверка на данных.
    Право проверяет вызывающий: сервис роли не сравнивает.
    """
    version = await catalog.get_metric_version(
        session, company_id=company_id, version_id=version_id
    )
    await _sign(
        session,
        company_id=company_id,
        actor_id=actor_id,
        object_type=METRIC_VERSION,
        version=version,
    )
    return version


async def verify_example_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    version_id: uuid.UUID,
) -> QueryExampleVersion:
    version = await catalog.get_example_version(
        session, company_id=company_id, version_id=version_id
    )
    await _sign(
        session,
        company_id=company_id,
        actor_id=actor_id,
        object_type=EXAMPLE_VERSION,
        version=version,
    )
    return version


async def _sign(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    object_type: str,
    version: MetricVersion | QueryExampleVersion,
) -> None:
    if version.verified_at is not None:
        raise ConflictError("version_already_verified")
    run = await warehouse.successful_check(
        session, company_id=company_id, object_type=object_type, object_id=version.id
    )
    if run is None:
        raise ConflictError("version_not_checked")

    version.verified_by = actor_id
    version.verified_at = datetime.now(UTC)
    await session.flush()
    audit.record(
        session,
        action=f"catalog.{object_type}.verified",
        object_type=object_type,
        object_id=version.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"query_run_id": str(run.id), "aggregates": run.result_aggregates},
    )


async def finish_check(
    session: AsyncSession, *, run_id: uuid.UUID, settings: Settings
) -> QueryStatus:
    """Выполнить проверку в воркере и записать агрегаты.

    Запрос выполняет общий исполнитель, агрегаты считает каталог: `warehouse`
    не знает, что такое «значение метрики», а каталог не ходит в хранилище.
    """
    executed = await runner.execute(session, run_id=run_id, settings=settings)
    run = executed.run
    if executed.result is None or run.object_id is None:
        return QueryStatus(run.status)

    metric: Metric | None = None
    if run.object_type == METRIC_VERSION:
        version = await catalog.get_metric_version(
            session, company_id=run.company_id, version_id=run.object_id
        )
        metric = await catalog.get_metric(
            session, company_id=run.company_id, metric_id=version.metric_id
        )
    await warehouse.record_aggregates(
        session,
        company_id=run.company_id,
        run_id=run.id,
        aggregates=aggregates(metric, executed.result),
    )
    return QueryStatus(run.status)
