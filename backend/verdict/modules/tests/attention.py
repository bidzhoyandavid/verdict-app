"""«На что обратить внимание» (R2, S9): типовые риски плана по правилам.

Правила — код, а не мнение модели: аналитик должен получать одно и то же
предупреждение на один и тот же план. Здесь только решение; факты собирает
`review.attention`, поэтому правила проверяются на эталонных планах без базы.

Это подсказки, а не запреты. Единственный запрет среди них — непроверенный SQL
метрики, и держит его `review.approve`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from verdict.modules.tests.models import RandomizationUnit

# Пороги методики по умолчанию; настройка под компанию — MLP (R8, M6).
#
# Меньше тысячи единиц на группу хватает только на очень крупный эффект: чаще
# всего это значит, что ожидания в плане завышены.
MIN_SAMPLE_PER_GROUP = 1_000
# Четыре недели: дольше в тест попадают сезонность и пользователи, сменившие
# устройство, а команда начинает подглядывать в результат.
MAX_COMFORTABLE_DAYS = 28


class AttentionCode(StrEnum):
    METRIC_SQL_UNVERIFIED = "metric_sql_unverified"
    METRIC_SQL_CHANGED = "metric_sql_changed"
    METRIC_ARCHIVED = "metric_archived"
    UNIT_MISMATCH = "unit_mismatch"
    UNUSUAL_UNIT = "unusual_unit"
    SMALL_SAMPLE = "small_sample"
    LONG_DURATION = "long_duration"
    DURATION_UNKNOWN = "duration_unknown"
    OVERLAP = "overlap"
    SIMILAR_TEST = "similar_test"
    ASSIGNMENTS_MISSING = "assignments_missing"
    ASSIGNMENTS_UNCHECKED = "assignments_unchecked"
    ASSIGNMENTS_PROBLEM = "assignments_problem"


class AttentionLevel(StrEnum):
    # С этим одобрить нельзя.
    BLOCKER = "blocker"
    WARNING = "warning"
    INFO = "info"


_ORDER = {AttentionLevel.BLOCKER: 0, AttentionLevel.WARNING: 1, AttentionLevel.INFO: 2}


@dataclass(frozen=True, slots=True)
class Attention:
    """Одно предупреждение. Текст составляет экран по коду и числам (RU/EN)."""

    code: AttentionCode
    level: AttentionLevel
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Facts:
    """Всё, что нужно правилам о плане и каталоге."""

    randomization_unit: Any = None
    estimate: dict[str, Any] = field(default_factory=dict)
    metric_unit: str | None = None
    metric_archived: bool = False
    metric_sql_verified: bool = False
    # SQL метрики сменился после того, как его закрепил план.
    metric_sql_changed: bool = False
    # Пересечения и похожие тесты: id, название и чем похожи.
    overlaps: tuple[dict[str, Any], ...] = ()
    similar: tuple[dict[str, Any], ...] = ()
    # Назначения (этап 7): каких полей нет; выводы последней проверки именно
    # этих полей (`None` — такую ещё не проверяли).
    assignments_missing: tuple[str, ...] = ()
    assignment_findings: tuple[str, ...] | None = None


def find(facts: Facts) -> list[Attention]:
    """Предупреждения по плану, сверху — то, что мешает одобрить."""
    found = [
        *_metric(facts),
        *_unit(facts),
        *_assignments(facts),
        *_numbers(facts),
        *_neighbours(facts),
    ]
    return sorted(found, key=lambda item: _ORDER[item.level])


def _metric(facts: Facts) -> list[Attention]:
    found: list[Attention] = []
    if not facts.metric_sql_verified:
        found.append(Attention(AttentionCode.METRIC_SQL_UNVERIFIED, AttentionLevel.BLOCKER))
    if facts.metric_sql_changed:
        found.append(Attention(AttentionCode.METRIC_SQL_CHANGED, AttentionLevel.WARNING))
    if facts.metric_archived:
        found.append(Attention(AttentionCode.METRIC_ARCHIVED, AttentionLevel.WARNING))
    return found


def _unit(facts: Facts) -> list[Attention]:
    unit = str(facts.randomization_unit or "").strip().lower()
    if not unit:
        return []
    found: list[Attention] = []
    if unit != RandomizationUnit.USER:
        found.append(Attention(AttentionCode.UNUSUAL_UNIT, AttentionLevel.WARNING, {"unit": unit}))
    # Делим по одному, а считаем по другому: наблюдения внутри единицы зависимы,
    # и обычный критерий занижает разброс. У «другое» сверять нечего.
    if facts.metric_unit not in (None, "other") and unit != facts.metric_unit:
        found.append(
            Attention(
                AttentionCode.UNIT_MISMATCH,
                AttentionLevel.WARNING,
                {"unit": unit, "metric_unit": facts.metric_unit},
            )
        )
    return found


def _assignments(facts: Facts) -> list[Attention]:
    """Без назначений анализ по плану не начнётся: где группы, он не знает.

    Предупреждение, а не запрет: назначения часто появляются вместе с задачей
    разработчику, и одобрять дизайн они не мешают. Спросит их анализ.
    """
    if facts.assignments_missing:
        return [
            Attention(
                AttentionCode.ASSIGNMENTS_MISSING,
                AttentionLevel.WARNING,
                {"fields": list(facts.assignments_missing)},
            )
        ]
    if facts.assignment_findings is None:
        return [Attention(AttentionCode.ASSIGNMENTS_UNCHECKED, AttentionLevel.INFO)]
    # «Назначений ещё нет» до запуска — норма: колонки проверены и без них.
    problems = [code for code in facts.assignment_findings if code != "no_assignments"]
    if problems:
        return [
            Attention(
                AttentionCode.ASSIGNMENTS_PROBLEM, AttentionLevel.WARNING, {"findings": problems}
            )
        ]
    return []


def _numbers(facts: Facts) -> list[Attention]:
    if not facts.estimate:
        return []
    found: list[Attention] = []
    per_group = facts.estimate.get("sample_per_group")
    if per_group is not None and per_group < MIN_SAMPLE_PER_GROUP:
        found.append(
            Attention(
                AttentionCode.SMALL_SAMPLE,
                AttentionLevel.WARNING,
                {"sample_per_group": per_group, "threshold": MIN_SAMPLE_PER_GROUP},
            )
        )
    days = facts.estimate.get("days")
    if days is None:
        found.append(Attention(AttentionCode.DURATION_UNKNOWN, AttentionLevel.WARNING))
    elif days > MAX_COMFORTABLE_DAYS:
        found.append(
            Attention(
                AttentionCode.LONG_DURATION,
                AttentionLevel.WARNING,
                {"days": days, "threshold": MAX_COMFORTABLE_DAYS},
            )
        )
    return found


def _neighbours(facts: Facts) -> list[Attention]:
    found: list[Attention] = []
    if facts.overlaps:
        found.append(
            Attention(
                AttentionCode.OVERLAP, AttentionLevel.WARNING, {"tests": list(facts.overlaps)}
            )
        )
    if facts.similar:
        found.append(
            Attention(
                AttentionCode.SIMILAR_TEST, AttentionLevel.INFO, {"tests": list(facts.similar)}
            )
        )
    return found
