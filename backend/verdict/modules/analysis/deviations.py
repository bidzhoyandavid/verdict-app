"""Отклонения от плана при анализе (этап 7, шаг 6; правило 15.5).

Инструкция человека («без первых двух дней», «без Казахстана», «обрезать
выбросы», «добавь срез по платформе», правка SQL) становится отклонением из
закрытого списка типов. Список закрыт в коде, а не в промпте: модель может
предложить только то, что здесь описано, и ничего сверх — иначе отказ.

Отклонение не выполняется само: прогон с отклонениями ждёт подтверждения
аналитика, подписавшего действующий план (`service.confirm`). Здесь — только
форма отклонений, проверка их против плана и влияние на мощность.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from verdict.core.errors import ConflictError, register_messages
from verdict.modules.analysis import power
from verdict.modules.tests.schemas import ColumnName

register_messages(
    {
        "deviation_invalid": {
            "ru": "Отклонение не по форме: такого типа или параметров нет.",
            "en": "The deviation is malformed: no such type or parameters.",
        },
        "deviation_window_empty": {
            "ru": "После сужения окна от периода теста ничего не остаётся.",
            "en": "Narrowing the window leaves nothing of the test period.",
        },
        "deviation_unknown_segment": {
            "ru": "Такого среза нет ни в плане, ни среди добавленных.",
            "en": "There is no such segment in the plan or among the added ones.",
        },
        "deviation_segment_exists": {
            "ru": "Этот срез уже есть.",
            "en": "This segment is already there.",
        },
        "deviation_unknown_metric": {
            "ru": "Такой метрики нет в плане сравнений.",
            "en": "There is no such metric in the comparison plan.",
        },
        "deviation_needs_warehouse": {
            "ru": "Окно и правка SQL возможны только для анализа из хранилища.",
            "en": "Window and SQL edits are only possible when analysing from the warehouse.",
        },
        "deviation_segment_not_mapped": {
            "ru": "Срез не сопоставлен с колонкой файла.",
            "en": "The segment is not mapped to a file column.",
        },
        "deviation_duplicate": {
            "ru": "Отклонение этого вида уже задано: поправьте его, а не добавляйте второе.",
            "en": "A deviation of this kind is already set: edit it instead of adding another.",
        },
    }
)

MAX_DEVIATIONS = 20
Instruction = Field(default="", max_length=2000)


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Слова человека, из которых вышло отклонение: видны аналитику при подтверждении.
    instruction: str = Instruction


class Window(_Base):
    """Исключить даты — в MVP только сужение окна с начала или с конца."""

    type: Literal["window"]
    drop_first_days: int = Field(default=0, ge=0, le=365)
    drop_last_days: int = Field(default=0, ge=0, le=365)


class ExcludeSegmentValues(_Base):
    type: Literal["exclude_segment_values"]
    segment: ColumnName
    values: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        min_length=1, max_length=50
    )


class Outliers(_Base):
    """Обрезать сверху по квантилю объединённых групп. Без метрики — для всех."""

    type: Literal["outliers"]
    metric_id: uuid.UUID | None = None
    upper_q: float = Field(default=0.99, ge=0.9, le=0.9999)


class AddSegment(_Base):
    type: Literal["add_segment"]
    column: ColumnName


class SqlEdit(_Base):
    """Свой SQL метрики вместо проверенного — тем же договором строки на единицу."""

    type: Literal["sql_edit"]
    metric_id: uuid.UUID
    sql: str = Field(min_length=1, max_length=20_000)


Deviation = Annotated[
    Window | ExcludeSegmentValues | Outliers | AddSegment | SqlEdit, Field(discriminator="type")
]
TYPES = ("window", "exclude_segment_values", "outliers", "add_segment", "sql_edit")
_LIST = TypeAdapter(list[Deviation])
# Отклонения над запросом: меняют SQL, поэтому запросы прогона собираются заново.
QUERY_TYPES = frozenset({"window", "add_segment", "sql_edit"})


def parse(items: list[dict[str, Any]]) -> list[Deviation]:
    if len(items) > MAX_DEVIATIONS:
        raise ConflictError("deviation_invalid", {"max": MAX_DEVIATIONS})
    try:
        return _LIST.validate_python(items)
    except ValidationError as error:
        raise ConflictError(
            "deviation_invalid",
            {
                "errors": [
                    {"field": ".".join(str(part) for part in item["loc"]), "code": item["type"]}
                    for item in error.errors()
                ][:10]
            },
        ) from error


def check(
    found: list[Deviation],
    *,
    plan: dict[str, Any],
    analysis: dict[str, Any],
    from_file: bool,
    file_segments: dict[str, str] | None,
    period: tuple[datetime, datetime] | None,
) -> None:
    """Отклонения против плана: только то, что анализ сможет выполнить."""
    metrics = {str(item["metric_id"]) for item in analysis.get("metrics") or ()}
    segments = list(plan.get("segment_columns") or ())
    seen: set[str] = set()
    for item in found:
        if item.type == "window" and "window" in seen:
            raise ConflictError("deviation_duplicate", {"type": item.type})
        seen.add(item.type)
        if item.type in ("window", "sql_edit") and from_file:
            raise ConflictError("deviation_needs_warehouse", {"type": item.type})
        if isinstance(item, Window):
            if item.drop_first_days == 0 and item.drop_last_days == 0:
                raise ConflictError("deviation_invalid", {"type": item.type})
            if period is not None and _days(*narrowed(period, [item])) <= 0:
                raise ConflictError("deviation_window_empty")
        elif isinstance(item, AddSegment):
            if item.column in segments:
                raise ConflictError("deviation_segment_exists", {"segment": item.column})
            if from_file and item.column not in (file_segments or {}):
                raise ConflictError("deviation_segment_not_mapped", {"segment": item.column})
            segments.append(item.column)
        elif isinstance(item, ExcludeSegmentValues):
            # Срез должен быть известен к этому месту: план или добавленный выше.
            if item.segment not in segments:
                raise ConflictError("deviation_unknown_segment", {"segment": item.segment})
        elif isinstance(item, Outliers | SqlEdit):
            if item.metric_id is not None and str(item.metric_id) not in metrics:
                raise ConflictError("deviation_unknown_metric", {"metric_id": str(item.metric_id)})
            if isinstance(item, SqlEdit) and str(item.metric_id) in {
                str(other.metric_id)
                for other in found
                if isinstance(other, SqlEdit) and other is not item
            }:
                raise ConflictError("deviation_duplicate", {"type": item.type})


# --- применение ----------------------------------------------------------------------


def stored(items: list[dict[str, Any]]) -> list[Deviation]:
    """Отклонения прогона из базы. Неизвестное — пропуск: старый прогон не ломает анализ."""
    found: list[Deviation] = []
    for item in items:
        try:
            found.append(_LIST.validate_python([_bare(item)])[0])
        except ValidationError:
            continue
    return found


def _bare(item: dict[str, Any]) -> dict[str, Any]:
    # В базе рядом с параметрами лежат служебные поля: влияние, прежний SQL,
    # пометка вариации проверки (этап 8).
    return {
        key: value for key, value in item.items() if key not in {"impact", "sql_before", "check"}
    }


def narrowed(
    period: tuple[datetime, datetime], found: list[Deviation]
) -> tuple[datetime, datetime]:
    start, end = period
    for item in found:
        if isinstance(item, Window):
            start += timedelta(days=item.drop_first_days)
            end -= timedelta(days=item.drop_last_days)
    return start, end


def segments(plan: dict[str, Any], found: list[Deviation]) -> list[str]:
    """Срезы анализа: из плана, затем добавленные — в этом порядке их строит запрос."""
    return [
        *(plan.get("segment_columns") or ()),
        *(item.column for item in found if isinstance(item, AddSegment)),
    ]


def added_segments(found: list[Deviation]) -> list[str]:
    return [item.column for item in found if isinstance(item, AddSegment)]


def sql_for(found: list[Deviation], metric_id: str) -> str | None:
    for item in found:
        if isinstance(item, SqlEdit) and str(item.metric_id) == metric_id:
            return item.sql
    return None


def _days(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 86_400


# --- влияние на мощность -------------------------------------------------------------


def impact(
    item: Deviation,
    *,
    period: tuple[datetime, datetime] | None,
    estimate: dict[str, Any],
    baseline_std: float | None = None,
) -> dict[str, Any]:
    """Что отклонение делает с выборкой и мощностью. Считает код, а не модель.

    - Окно — меньше дней, значит меньше единиц: какой эффект ловится теперь.
    - Исключение значений среза — меньше единиц, сколько — видно только по данным.
    - Выбросы — выборка та же, меняется разброс и сам эффект.
    - Добавленный срез — расчёт по плану не меняется, сравнений по срезам больше.
    - Правка SQL — другое определение метрики: выводы с планом несравнимы напрямую.
    """
    if isinstance(item, Window):
        if period is None:
            return {"kind": "window"}
        before = _days(*period)
        after = _days(*narrowed(period, [item]))
        found: dict[str, Any] = {
            "kind": "window",
            "days_before": round(before, 2),
            "days_after": round(after, 2),
            "sample_share": round(after / before, 4) if before > 0 else None,
        }
        reached = _mde(estimate, baseline_std, days=after)
        if reached is not None:
            found["mde_relative_before"] = estimate.get("mde_relative")
            found["mde_relative_after"] = reached
        return found
    if isinstance(item, ExcludeSegmentValues):
        return {"kind": "fewer_units_unknown"}
    if isinstance(item, Outliers):
        return {"kind": "same_sample"}
    if isinstance(item, AddSegment):
        return {"kind": "more_segment_comparisons"}
    return {"kind": "metric_redefined"}


def _mde(estimate: dict[str, Any], std: float | None, *, days: float) -> float | None:
    """Какой относительный эффект ловится за `days` дней при трафике и базе из плана."""
    baseline = estimate.get("baseline")
    per_day = estimate.get("units_per_day")
    metric_type = estimate.get("metric_type")
    if not baseline or not per_day or not metric_type or days < 1:
        return None
    try:
        reached = power.mde_for_days(
            metric_type=metric_type,
            baseline=power.Baseline(value=float(baseline), std=std, units_per_day=float(per_day)),
            days=int(days),
            design=power.Design(
                variants=len(estimate.get("shares") or ()) or 2,
                shares=tuple(float(share) for share in estimate.get("shares") or ()),
                alpha=float(estimate.get("alpha") or power.DEFAULT_ALPHA),
                power=float(estimate.get("power") or power.DEFAULT_POWER),
            ),
        )
    except (ConflictError, ValueError, ZeroDivisionError):
        return None
    return reached.mde_relative
