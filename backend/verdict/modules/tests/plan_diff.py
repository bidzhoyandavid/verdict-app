"""Разница двух версий плана: «поле — было — стало» (S9b-3, H1).

Считает сервер, а не экран: один и тот же список видят аналитик, продакт в
письме и журнал.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from verdict.modules.tests.models import TestPlanVersion
from verdict.modules.tests.schemas import PlanDoc

_ORDER = {name: index for index, name in enumerate(PlanDoc.model_fields)}


class ChangeGroup(StrEnum):
    # Поля плана и обязательные ответы: для человека это один список.
    PLAN = "plan"
    # Пересчитанные числа: следствие правки, а не сама правка.
    ESTIMATE = "estimate"
    # Закреплённая версия SQL метрики.
    METRIC_SQL = "metric_sql"
    # Запрос, из которого взяты базовые значения.
    BASELINE_SQL = "baseline_sql"


@dataclass(frozen=True, slots=True)
class Change:
    group: ChangeGroup
    field: str
    before: Any
    after: Any


def merged_fields(version: TestPlanVersion) -> dict[str, Any]:
    """План и ответы одним списком. При совпадении имён главное — поле плана."""
    return {**(version.answers or {}), **(version.plan or {})}


def compare(before: TestPlanVersion, after: TestPlanVersion) -> list[Change]:
    changes = _changed(ChangeGroup.PLAN, merged_fields(before), merged_fields(after))
    changes += _changed(ChangeGroup.ESTIMATE, before.estimate or {}, after.estimate or {})
    for group, name in (
        (ChangeGroup.METRIC_SQL, "metric_version_id"),
        (ChangeGroup.BASELINE_SQL, "baseline_run_id"),
    ):
        old, new = getattr(before, name), getattr(after, name)
        if old != new:
            changes.append(
                Change(
                    group=group,
                    field=name,
                    before=str(old) if old else None,
                    after=str(new) if new else None,
                )
            )
    return changes


def _changed(group: ChangeGroup, before: dict[str, Any], after: dict[str, Any]) -> list[Change]:
    # Порядок задан схемой плана: JSONB порядок ключей не хранит, и список,
    # взятый из самих документов, прыгал бы между запросами.
    names = sorted({*after, *before}, key=lambda name: (_ORDER.get(name, len(_ORDER)), name))
    return [
        Change(group=group, field=name, before=before.get(name), after=after.get(name))
        for name in names
        if before.get(name) != after.get(name)
    ]
