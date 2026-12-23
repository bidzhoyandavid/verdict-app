"""Пересечения с идущими тестами (T8, S8, S9 «на что обратить внимание»).

Зачем: два теста на одной аудитории портят друг другу результат, а два теста
на одной метрике делают вывод неразличимым — эффект одного попадёт в другой.
Найти это нужно на дизайне, а не после запуска.

Что считается пересечением в MVP (смысловой разбор аудитории — MLP):

| Повод | Почему важно |
|---|---|
| Та же главная метрика | эффекты складываются в одной цифре, вывод не разделить |
| Та же команда | скорее всего те же пользователи и те же экраны |
| Та же платформа | пересечение по аудитории вероятно, но не обязательно |

Оценка — не запрет: решение принимает человек, предупреждение только видно на
экране и уходит ассистенту как факт (раздел 8).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from verdict.modules.tests.models import Test


class OverlapReason(StrEnum):
    SAME_METRIC = "same_metric"
    SAME_TEAM = "same_team"
    SAME_PLATFORM = "same_platform"


class OverlapLevel(StrEnum):
    """Насколько тревожно. Метрика — выше всего: вывод будет неразличим."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


LEVEL_OF: dict[OverlapReason, OverlapLevel] = {
    OverlapReason.SAME_METRIC: OverlapLevel.HIGH,
    OverlapReason.SAME_TEAM: OverlapLevel.MEDIUM,
    OverlapReason.SAME_PLATFORM: OverlapLevel.LOW,
}

_ORDER = {OverlapLevel.HIGH: 0, OverlapLevel.MEDIUM: 1, OverlapLevel.LOW: 2}


@dataclass(frozen=True, slots=True)
class Overlap:
    """Один пересекающийся тест и чем именно он мешает."""

    test_id: uuid.UUID
    name: str
    status: str
    reasons: tuple[OverlapReason, ...]
    level: OverlapLevel


def find(planned: Test, running: list[Test]) -> list[Overlap]:
    """Пересечения теста `planned` с идущими тестами компании.

    Сам тест в список не попадает — его исключает запрос (`running_tests`),
    а здесь на всякий случай сверяется ещё и идентификатор.
    """
    found: list[Overlap] = []
    for other in running:
        if other.id == planned.id:
            continue
        reasons = _reasons(planned, other)
        if not reasons:
            continue
        level = min((LEVEL_OF[reason] for reason in reasons), key=lambda one: _ORDER[one])
        found.append(
            Overlap(
                test_id=other.id,
                name=other.title,
                status=other.status,
                reasons=reasons,
                level=level,
            )
        )
    # Сверху то, что опаснее: экран показывает первые строки, а не все.
    return sorted(found, key=lambda overlap: (_ORDER[overlap.level], overlap.name))


def as_dicts(overlaps: list[Overlap]) -> list[dict[str, object]]:
    """Для JSONB версии плана и для ответа API — без объектов SQLAlchemy."""
    return [
        {
            "test_id": str(overlap.test_id),
            "name": overlap.name,
            "status": overlap.status,
            "reasons": [reason.value for reason in overlap.reasons],
            "level": overlap.level.value,
        }
        for overlap in overlaps
    ]


def _reasons(planned: Test, other: Test) -> tuple[OverlapReason, ...]:
    reasons: list[OverlapReason] = []
    if (
        planned.primary_metric_id is not None
        and planned.primary_metric_id == other.primary_metric_id
    ):
        reasons.append(OverlapReason.SAME_METRIC)
    if planned.team_id == other.team_id:
        reasons.append(OverlapReason.SAME_TEAM)
    if planned.platform == other.platform:
        reasons.append(OverlapReason.SAME_PLATFORM)
    return tuple(reasons)
