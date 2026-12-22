"""Вердикт по правилу решения: что показал тест (ТЗ V3).

Правило — код, а не поле свободного текста плана: текст «правила решения»
объясняет намерение людям, а считать по нему нельзя. Код читает план так же,
как его читает аналитик при одобрении:

- вариант выигрывает, если главная метрика значимо (после поправки) сдвинулась
  в хорошую сторону и ни один ограничитель этого варианта значимо не ухудшился;
- выигрыш с ухудшением ограничителя — компромисс: решают люди;
- главная метрика значимо хуже у всех вариантов без выигрыша — откатывать;
- значимого сдвига нет: при набранной выборке — эффекта нет (в пределах MDE),
  при недоборе — данных не хватило.

Отклонения данных (SRM, единицы в двух группах, недобор, досрочная остановка)
не меняют код вердикта, а идут рядом оговорками: их взвешивает проверка вывода.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from verdict.modules.analysis.comparisons import Role


class Verdict(StrEnum):
    SHIP = "ship"
    TRADEOFF = "tradeoff"
    ROLLBACK = "rollback"
    NO_EFFECT = "no_effect"
    INCONCLUSIVE = "inconclusive"


class Outcome(StrEnum):
    BETTER = "better"
    WORSE = "worse"
    FLAT = "flat"


def outcome(row: dict[str, Any], direction: str) -> Outcome:
    """Сдвиг метрики в терминах «лучше или хуже», с учётом её направления."""
    if not row.get("significant") or row.get("absolute_diff") is None:
        return Outcome.FLAT
    up = row["absolute_diff"] > 0
    good = up if direction != "down" else not up
    return Outcome.BETTER if good else Outcome.WORSE


def decide(
    metrics: list[dict[str, Any]], *, variants: list[str], powered: bool, caveats: list[str]
) -> dict[str, Any]:
    """Вердикт и причины. `metrics` — результат с полем `outcome` у сравнений."""
    primary = next(metric for metric in metrics if metric["role"] == Role.PRIMARY)
    by_variant = {row["variant"]: row for row in primary["comparisons"]}
    harmed: dict[str, list[str]] = {name: [] for name in variants}
    for metric in metrics:
        if metric["role"] != Role.GUARDRAIL:
            continue
        for row in metric["comparisons"]:
            if row["outcome"] == Outcome.WORSE:
                harmed[row["variant"]].append(metric["metric_id"])

    winners = [
        name for name in variants if by_variant.get(name, {}).get("outcome") == Outcome.BETTER
    ]
    clean_winners = [name for name in winners if not harmed[name]]
    losers = [name for name in variants if by_variant.get(name, {}).get("outcome") == Outcome.WORSE]

    if clean_winners:
        # Из нескольких победителей — с наибольшим сдвигом в хорошую сторону.
        sign = -1 if primary.get("direction") == "down" else 1
        best = max(clean_winners, key=lambda name: sign * by_variant[name]["absolute_diff"])
        code, variant = Verdict.SHIP, best
    elif winners:
        code, variant = Verdict.TRADEOFF, winners[0]
    elif losers:
        # Хуже хотя бы один вариант, а лучше — ни один: катить нечего.
        code, variant = Verdict.ROLLBACK, None
    elif powered:
        code, variant = Verdict.NO_EFFECT, None
    else:
        code, variant = Verdict.INCONCLUSIVE, None

    return {
        "code": code.value,
        "variant": variant,
        "winners": winners,
        "losers": losers,
        "guardrails_worse": {name: ids for name, ids in harmed.items() if ids},
        "powered": powered,
        "caveats": caveats,
    }
