"""Запрос анализа «назначения × метрика» (этап 7, шаг 4).

Строка на единицу из назначения: единица, вариант, значения сегментов и
значение метрики. Собирает код — из полей назначений плана и проверенного SQL
метрики; человек его не пишет, поэтому это «запрос строго по плану» (15.5).

- Назначения сворачиваются по единице: вариант — наименьший, `variants_seen` —
  сколько разных было. Единицы в нескольких вариантах конвейер видит и
  решает о них сам, а не теряет их в join.
- Метрика присоединяется LEFT JOIN: единица без событий метрики остаётся в
  выборке с пустым значением, и конвейер считает её нулём (решение этапа 7).
- Период — `{start}`/`{end}` шаблона: и для метрики, и для времени назначения.
- Метрика с днём (ADR-0006) отдаёт строку на единицу × день: колонка `day`
  идёт в ответ, сворачивает строки по единице конвейер.

Имена колонок — простые идентификаторы (`PlanDoc`), значения — параметры.
Внутренние имена с префиксом `v_`: в ClickHouse псевдоним виден во всём
запросе и иначе подменил бы колонку.
"""

from __future__ import annotations

from typing import Any

from verdict.modules.catalog.models import MetricType

UNIT = "unit_id"
VARIANT = "variant"
SEEN = "variants_seen"
DAY = "day"


def segment_column(index: int) -> str:
    return f"segment_{index}"


def metric_columns(metric_type: MetricType | str) -> tuple[str, ...]:
    if MetricType(metric_type) is MetricType.RATIO:
        return ("numerator", "denominator")
    return ("value",)


def build(
    plan: dict[str, Any],
    *,
    metric_sql: str,
    metric_type: MetricType | str,
    extra_segments: list[str] | None = None,
    day: bool = False,
) -> str:
    """Текст шаблона: `{start}`, `{end}` и, если назначения делят тесты, `{experiment}`.

    `extra_segments` — сегменты, добавленные отклонением (этап 7, шаг 6);
    в выборку они идут так же, как сегменты плана.
    """
    unit, variant = plan["assignment_unit_column"], plan["assignment_variant_column"]
    segments = [*(plan.get("segment_columns") or ()), *(extra_segments or ())]
    inner = [
        f"{unit} AS v_unit",
        f"min({variant}) AS v_variant",
        f"count(DISTINCT {variant}) AS v_seen",
    ]
    inner += [f"min({column}) AS v_segment_{index}" for index, column in enumerate(segments)]

    conditions: list[str] = []
    if plan.get("assignment_experiment_column"):
        conditions.append(f"{plan['assignment_experiment_column']} = {{experiment}}")
    if plan.get("assignment_time_column"):
        time_column = plan["assignment_time_column"]
        conditions += [f"{time_column} >= {{start}}", f"{time_column} < {{end}}"]
    where = f"\nWHERE {' AND '.join(conditions)}" if conditions else ""

    outer = [f"a.v_unit AS {UNIT}", f"a.v_variant AS {VARIANT}", f"a.v_seen AS {SEEN}"]
    outer += [f"a.v_segment_{index} AS {segment_column(index)}" for index in range(len(segments))]
    if day:
        outer.append(f"m.{DAY} AS {DAY}")
    outer += [f"m.{column} AS {column}" for column in metric_columns(metric_type)]

    metric = metric_sql.strip().rstrip(";").strip()
    return (
        f"SELECT {', '.join(outer)}\n"
        f"FROM (\nSELECT {', '.join(inner)}\nFROM {plan['assignment_table']}{where}\n"
        f"GROUP BY {unit}\n) AS a\n"
        f"LEFT JOIN (\n{metric}\n) AS m ON m.unit_id = a.v_unit"
    )
