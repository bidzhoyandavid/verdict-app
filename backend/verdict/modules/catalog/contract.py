"""Договор SQL метрики: строка на единицу (этап 7, решение основателя 2026-12-21).

SQL метрики возвращает по строке на единицу наблюдения: `unit_id` и `value`
(доля — 0 или 1, среднее — число) или `unit_id`, `numerator`, `denominator`
(отношение). Анализ соединяет эти строки с таблицей назначений по `unit_id`, и
так же выглядит файл, загруженный вместо хранилища: один код считает оба.

Необязательная колонка `day` (ADR-0006) — день события: тогда строк по
нескольку на единицу, значения за дни складываются (у доли — максимум). По дням
отчёт рисует динамику; всё остальное считается по единице, как без дней.

Проверке метрики и базовому значению строки не нужны — нужны агрегаты. Их
считает обёртка (`wrap`) прямо в хранилище: строки при проверке его не
покидают, а разброс (`std`) берётся из данных, а не из рук. Обёртка — текст
вокруг шаблона, а не дерево разбора: `{start}` до подстановки не разберёт ни
один диалект, а сама обёртка местозаполнителей не содержит.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from verdict.core.errors import ConflictError, register_messages
from verdict.modules.catalog.models import MetricType
from verdict.modules.warehouse import sqlguard, template
from verdict.modules.warehouse.models import Driver

register_messages(
    {
        "metric_sql_contract": {
            "ru": "SQL метрики должен вернуть строку на единицу: unit_id и value, "
            "для отношения — unit_id, numerator и denominator.",
            "en": "The metric SQL must return one row per unit: unit_id and value, "
            "or unit_id, numerator and denominator for a ratio.",
        },
    }
)

UNIT_ID = "unit_id"
DAY = "day"
# Подставное имя таблицы назначений: разбирать запрос нужно раньше, чем её выбрали.
EXPOSURE_PLACEHOLDER = "verdict_exposure_placeholder"
# Имя подзапроса в обёртке: колонки метрики читаются через него во всех диалектах.
ALIAS = "verdict_metric"
# Имя подзапроса дней внутри обёртки: своё, чтобы не спорить с внешним.
DAY_ALIAS = "verdict_metric_days"

# Агрегатные функции по диалектам. В ClickHouse есть и имена в стиле SQL, но
# родные надёжнее: они не зависят от настройки регистра на сервере клиента.
_FUNCTIONS: dict[Driver, dict[str, str]] = {
    Driver.POSTGRES: {"std": "stddev_samp", "var": "var_samp", "cov": "covar_samp"},
    Driver.CLICKHOUSE: {"std": "stddevSamp", "var": "varSamp", "cov": "covarSamp"},
    Driver.BIGQUERY: {"std": "STDDEV_SAMP", "var": "VAR_SAMP", "cov": "COVAR_SAMP"},
}


def columns_for(metric_type: MetricType | str) -> tuple[str, ...]:
    if MetricType(metric_type) is MetricType.RATIO:
        return (UNIT_ID, "numerator", "denominator")
    return (UNIT_ID, "value")


def sample_values() -> dict[str, Any]:
    """Значения шаблона для разбора: границы периода, тест и таблица назначений."""
    now = datetime.now(UTC)
    return {"start": now, "end": now, "experiment": "sample", "exposure": EXPOSURE_PLACEHOLDER}


def output_columns(sql: str, *, driver: Driver, default_schema: str = "") -> list[str] | None:
    rendered = template.render(
        sql, driver=driver, values=sample_values(), default_schema=default_schema
    )
    return sqlguard.output_columns(rendered.sql_for_guard, driver=driver)


def require_columns(
    sql: str, *, metric_type: MetricType | str, driver: Driver, default_schema: str = ""
) -> None:
    """Отказ, если разбор видит, что нужных колонок нет. `*` разбор не раскроет —
    тогда колонки проверит само хранилище при выполнении обёртки."""
    found = output_columns(sql, driver=driver, default_schema=default_schema)
    if found is None:
        return
    wanted = columns_for(metric_type)
    missing = [name for name in wanted if name not in found]
    if missing:
        raise ConflictError(
            "metric_sql_contract", {"columns": ", ".join(wanted), "missing": ", ".join(missing)}
        )


def has_day(sql: str, *, driver: Driver, default_schema: str = "") -> bool:
    """Строки метрики по дням. `*` разбор не раскроет — тогда считаем, что дня
    нет: расчёт верен и так, теряется только динамика."""
    try:
        found = output_columns(sql, driver=driver, default_schema=default_schema)
    except (sqlguard.SqlGuardError, template.TemplateError):
        return False
    return found is not None and DAY in found


def is_unit_rows(sql: str, *, driver: Driver, default_schema: str = "") -> bool:
    """Запрос по договору метрики: есть `unit_id`. Так `run_query` ассистента
    узнаёт, что строки нужно свернуть в агрегаты, а не читать первую."""
    try:
        found = output_columns(sql, driver=driver, default_schema=default_schema)
    except (sqlguard.SqlGuardError, template.TemplateError):
        return False
    return found is not None and UNIT_ID in found


def by_unit(sql: str, *, metric_type: MetricType | str) -> str:
    """Строки «единица × день» → строка на единицу: дни складываются, у доли —
    максимум. `sum` пустых — пусто: единица без значений остаётся пустой."""
    inner = sql.strip().rstrip(";").strip()
    if MetricType(metric_type) is MetricType.RATIO:
        measures = [
            f"sum({DAY_ALIAS}.numerator) AS numerator",
            f"sum({DAY_ALIAS}.denominator) AS denominator",
        ]
    elif MetricType(metric_type) is MetricType.PROPORTION:
        measures = [f"max({DAY_ALIAS}.value) AS value"]
    else:
        measures = [f"sum({DAY_ALIAS}.value) AS value"]
    return (
        f"SELECT {DAY_ALIAS}.{UNIT_ID} AS {UNIT_ID}, {', '.join(measures)}\n"
        f"FROM (\n{inner}\n) AS {DAY_ALIAS}\nGROUP BY {DAY_ALIAS}.{UNIT_ID}"
    )


def wrap(sql: str, *, metric_type: MetricType | str, driver: Driver, day: bool = False) -> str:
    """Агрегаты метрики одним запросом: одна строка, сколько бы ни было единиц.

    `day` — строки по дням: сначала они сворачиваются по единице, иначе
    «единицей» посчитался бы каждый день.

    `filled` — сколько единиц со значением: пустые значения — это чаще всего
    неверный join, и их доля видна при проверке. Отношению нужны дисперсии и
    ковариация: без них не посчитать разброс отношения на единицу (дельта-метод).
    """
    names = _FUNCTIONS[driver]
    inner = by_unit(sql, metric_type=metric_type) if day else sql.strip().rstrip(";").strip()
    # Колонки — через имя подзапроса: в ClickHouse псевдоним `avg(value) AS value`
    # виден во всём запросе и иначе подменил бы колонку внутри `stddevSamp(value)`.
    value, numerator, denominator = (
        f"{ALIAS}.{name}" for name in ("value", "numerator", "denominator")
    )
    if MetricType(metric_type) is MetricType.RATIO:
        columns = [
            "count(*) AS units",
            f"count({denominator}) AS filled",
            f"sum({numerator}) AS numerator",
            f"sum({denominator}) AS denominator",
            f"{names['var']}({numerator}) AS numerator_var",
            f"{names['var']}({denominator}) AS denominator_var",
            f"{names['cov']}({numerator}, {denominator}) AS covariance",
        ]
    else:
        columns = [
            "count(*) AS units",
            f"count({value}) AS filled",
            f"avg({value}) AS value",
            f"{names['std']}({value}) AS std",
        ]
    return f"SELECT {', '.join(columns)}\nFROM (\n{inner}\n) AS {ALIAS}"


def wrapper(metric_type: MetricType | str) -> Callable[[Driver], Callable[[str], str]]:
    """Обёртка для `runner.plan`: драйвер известен только там, где выбрано подключение.

    Договор проверяется тут же: запрос без `unit_id` после обёртки посчитал бы
    одну «единицу» и выдал агрегаты как настоящие.
    """

    def for_driver(driver: Driver) -> Callable[[str], str]:
        def apply(sql: str) -> str:
            require_columns(sql, metric_type=metric_type, driver=driver)
            return wrap(
                sql,
                metric_type=metric_type,
                driver=driver,
                day=has_day(sql, driver=driver),
            )

        return apply

    return for_driver
