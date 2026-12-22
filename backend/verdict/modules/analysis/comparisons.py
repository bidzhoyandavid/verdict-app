"""План сравнений и метод анализа (этап 7, шаг 3).

Решает код, а не модель и не поле свободного текста: метод — по типу метрики,
поправки — по роли метрики и числу вариантов. План пишется в версию плана теста
и замораживается вместе с ней; анализ берёт его оттуда, а не выбирает заново —
иначе смена типа метрики в каталоге после одобрения тихо поменяла бы тест.

- доля — z-тест двух долей, среднее — t-тест Уэлча, отношение — дельта-метод;
- главная метрика: каждый вариант против контроля, при нескольких вариантах —
  Бонферрони (так же считает предрасчёт, `power.estimate`);
- дополнительные метрики и ограничители — Бенджамини–Хохберг внутри своей роли:
  их много, и Бонферрони сделал бы их слепыми.

Вход — числа и строки, выход — словарь: ни базы, ни знания о тестах.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from verdict.modules.analysis.power import DEFAULT_ALPHA


class Method(StrEnum):
    Z_TEST = "z_test_proportions"
    WELCH_T = "welch_t_test"
    DELTA = "delta_method"


class Role(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    GUARDRAIL = "guardrail"


class Correction(StrEnum):
    NONE = "none"
    BONFERRONI = "bonferroni"
    BH = "benjamini_hochberg"


METHOD_OF: dict[str, Method] = {
    "proportion": Method.Z_TEST,
    "mean": Method.WELCH_T,
    "ratio": Method.DELTA,
}


@dataclass(frozen=True, slots=True)
class MetricRef:
    id: str
    metric_type: str
    role: Role


def build(
    metrics: list[MetricRef], *, variants: int | None, alpha: float = DEFAULT_ALPHA
) -> dict[str, Any]:
    """План сравнений. Без главной метрики плана нет — пустой словарь.

    Метрика неизвестного типа в план не входит: считать её нечем, и это видно
    по её отсутствию, а не по выдуманному методу.
    """
    if not any(metric.role is Role.PRIMARY for metric in metrics):
        return {}
    groups = max(int(variants or 2), 2)
    seen: set[str] = set()
    listed: list[dict[str, Any]] = []
    for metric in metrics:
        # Метрика в двух ролях считается один раз — в старшей: порядок входа
        # от главной к ограничителям.
        if metric.id in seen or metric.metric_type not in METHOD_OF:
            continue
        seen.add(metric.id)
        listed.append(
            {
                "metric_id": metric.id,
                "role": metric.role.value,
                "metric_type": metric.metric_type,
                "method": METHOD_OF[metric.metric_type].value,
            }
        )
    return {
        "alpha": alpha,
        "variants": groups,
        # Каждый вариант против контроля: столько сравнений у каждой метрики.
        "comparisons_per_metric": groups - 1,
        "corrections": {
            Role.PRIMARY.value: (Correction.BONFERRONI if groups > 2 else Correction.NONE).value,
            Role.SECONDARY.value: Correction.BH.value,
            Role.GUARDRAIL.value: Correction.BH.value,
        },
        "metrics": listed,
    }
