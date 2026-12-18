"""Разница двух версий плана: «поле — было — стало» (S9b-3, H1).

Считает сервер, а не экран: один и тот же список видят аналитик, продакт в
письме и журнал.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from verdict.modules.tests.models import TestPlanVersion


class ChangeGroup(StrEnum):
    # Поля плана и обязательные ответы: для человека это один список.
    PLAN = "plan"
    # Пересчитанные числа: следствие правки, а не сама правка.
    ESTIMATE = "estimate"
    # Закреплённая версия SQL метрики.
    METRIC_SQL = "metric_sql"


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
    if before.metric_version_id != after.metric_version_id:
        changes.append(
            Change(
                group=ChangeGroup.METRIC_SQL,
                field="metric_version_id",
                before=str(before.metric_version_id) if before.metric_version_id else None,
                after=str(after.metric_version_id) if after.metric_version_id else None,
            )
        )
    return changes


def _changed(group: ChangeGroup, before: dict[str, Any], after: dict[str, Any]) -> list[Change]:
    # Порядок — как в новой версии, убранные поля в конце: список не прыгает
    # между запросами.
    names = list(dict.fromkeys([*after, *before]))
    return [
        Change(group=group, field=name, before=before.get(name), after=after.get(name))
        for name in names
        if before.get(name) != after.get(name)
    ]
