"""«На что обратить внимание» на эталонных планах (R2): правила без базы."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from verdict.modules.tests.attention import (
    MAX_COMFORTABLE_DAYS,
    MIN_SAMPLE_PER_GROUP,
    AttentionLevel,
    Facts,
    find,
)

pytestmark = pytest.mark.stage_5

# Эталон без замечаний: каждый случай ниже портит в нём ровно одно.
GOOD = Facts(
    randomization_unit="user",
    estimate={"sample_per_group": 20_000, "days": 14},
    metric_unit="user",
    metric_sql_verified=True,
    # Назначения указаны и проверены, замечаний нет (этап 7).
    assignment_findings=(),
)


def codes(facts: Facts) -> list[str]:
    return [item.code.value for item in find(facts)]


def test_a_sound_plan_raises_nothing() -> None:
    assert find(GOOD) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"metric_sql_verified": False}, ["metric_sql_unverified"]),
        ({"metric_sql_changed": True}, ["metric_sql_changed"]),
        ({"metric_archived": True}, ["metric_archived"]),
        # Метрика на сессиях при делении по пользователям: единица обычная,
        # но с каталогом расходится.
        ({"metric_unit": "session"}, ["unit_mismatch"]),
        ({"metric_unit": "other"}, []),
        ({"randomization_unit": "session", "metric_unit": "session"}, ["unusual_unit"]),
        ({"randomization_unit": "device"}, ["unusual_unit", "unit_mismatch"]),
        # Ответ пишет и ассистент: регистр и пробелы — не повод для тревоги.
        ({"randomization_unit": " User "}, []),
        ({"estimate": {"sample_per_group": 300, "days": 7}}, ["small_sample"]),
        ({"estimate": {"sample_per_group": 20_000, "days": 60}}, ["long_duration"]),
        ({"estimate": {"sample_per_group": 20_000, "days": None}}, ["duration_unknown"]),
        ({"overlaps": ({"name": "Корзина"},)}, ["overlap"]),
        ({"similar": ({"name": "Прошлый"},)}, ["similar_test"]),
    ],
)
def test_each_risk_is_named(change: dict[str, Any], expected: list[str]) -> None:
    assert codes(replace(GOOD, **change)) == expected


def test_thresholds_are_inclusive() -> None:
    edge = {"sample_per_group": MIN_SAMPLE_PER_GROUP, "days": MAX_COMFORTABLE_DAYS}
    assert find(replace(GOOD, estimate=edge)) == []


def test_blockers_come_first() -> None:
    found = find(
        replace(
            GOOD,
            metric_sql_verified=False,
            estimate={"sample_per_group": 10, "days": 90},
            similar=({"name": "Прошлый"},),
        )
    )
    assert found[0].level is AttentionLevel.BLOCKER
    assert found[-1].level is AttentionLevel.INFO
