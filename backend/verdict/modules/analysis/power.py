"""Предрасчёт теста: выборка, срок, мощность, MDE (T7, этап 4, шаг 2).

Считает код, а не модель (ТЗ 9). Формулы живут в `abex`, здесь — то, что
превращает их в ответ на вопрос продакта «сколько ждать»:

- перевод относительного эффекта в абсолютный по базовому значению;
- поправка на неравные доли и на несколько вариантов;
- перевод размера выборки в срок по суточному трафику;
- обратная задача: какой эффект поймаем за выбранный срок (S8).

Что сюда не попадает: ни запросов к базе, ни знания о тестах. Вход — числа,
выход — числа; из-за этого предрасчёт проверяется независимой симуляцией, а не
сверкой с самим собой.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from abex.design.power import sample_size_mean, sample_size_proportion

from verdict.core.errors import ConflictError, register_messages

register_messages(
    {
        "power_needs_baseline": {
            "ru": "Для предрасчёта нужно базовое значение метрики.",
            "en": "The estimate needs the metric's baseline value.",
        },
        "power_needs_std": {
            "ru": "Для метрики-среднего нужен разброс (стандартное отклонение).",
            "en": "A mean metric needs its spread (standard deviation).",
        },
        "power_needs_effect": {
            "ru": "Укажите ожидаемый эффект.",
            "en": "Give the expected effect.",
        },
        "power_needs_traffic": {
            "ru": "Для срока нужен суточный трафик метрики.",
            "en": "The duration needs the metric's daily traffic.",
        },
        "power_bad_split": {
            "ru": "Доли вариантов должны быть положительными и давать в сумме 100 %.",
            "en": "The variant shares must be positive and add up to 100 %.",
        },
    }
)

# Стандарт методики по умолчанию (M6 — настройкой компании, MLP).
DEFAULT_ALPHA = 0.05
DEFAULT_POWER = 0.8
# Больше года ждать бессмысленно: столько держать тест никто не будет.
MAX_DAYS = 365


class EffectKind(StrEnum):
    """Как задан ожидаемый эффект: в процентах от базового или в единицах."""

    RELATIVE = "relative"
    ABSOLUTE = "absolute"


@dataclass(frozen=True, slots=True)
class Baseline:
    """Базовые значения метрики — из агрегатов запроса (шаг 5), не из модели.

    `value` для доли — сама доля в (0, 1); для среднего — среднее.
    `std` нужен только среднему и отношению: у доли разброс определяется самой
    долей.
    `units_per_day` — сколько единиц наблюдения приходит в сутки: по нему
    считается срок.
    """

    value: float
    std: float | None = None
    units_per_day: float | None = None


@dataclass(frozen=True, slots=True)
class Design:
    """Параметры дизайна из плана теста (T5): варианты, доли, α и мощность."""

    variants: int = 2
    # Доли в долях единицы, первая — контроль. Пусто — поровну.
    shares: tuple[float, ...] = ()
    alpha: float = DEFAULT_ALPHA
    power: float = DEFAULT_POWER


@dataclass(frozen=True, slots=True)
class Estimate:
    """Ответ предрасчёта. Числа — для экрана S8 и для ассистента, без прикрас."""

    metric_type: str
    baseline: float
    mde_absolute: float
    mde_relative: float | None
    alpha: float
    power: float
    # Сравнений контроля с вариантами; при трёх и более — поправка на них.
    comparisons: int
    alpha_per_comparison: float
    sample_per_group: int
    sample_total: int
    days: int | None
    units_per_day: float | None
    shares: tuple[float, ...]

    def as_dict(self) -> dict[str, Any]:
        """Для JSONB версии плана: ключи те же, что читает экран."""
        return {
            "metric_type": self.metric_type,
            "baseline": self.baseline,
            "mde_absolute": self.mde_absolute,
            "mde_relative": self.mde_relative,
            "alpha": self.alpha,
            "power": self.power,
            "comparisons": self.comparisons,
            "alpha_per_comparison": self.alpha_per_comparison,
            "sample_per_group": self.sample_per_group,
            "sample_total": self.sample_total,
            "days": self.days,
            "units_per_day": self.units_per_day,
            "shares": list(self.shares),
        }


def shares_of(design: Design) -> tuple[float, ...]:
    """Доли вариантов: заданные проверяются, пустые делятся поровну."""
    if not design.shares:
        if design.variants < 2:
            raise ConflictError("power_bad_split")
        return tuple(1 / design.variants for _ in range(design.variants))
    shares = tuple(float(share) for share in design.shares)
    if len(shares) < 2 or any(share <= 0 for share in shares):
        raise ConflictError("power_bad_split")
    if not math.isclose(sum(shares), 1.0, abs_tol=1e-6):
        raise ConflictError("power_bad_split")
    return shares


def estimate(
    *,
    metric_type: str,
    baseline: Baseline,
    effect: float,
    effect_kind: EffectKind = EffectKind.RELATIVE,
    design: Design | None = None,
) -> Estimate:
    """Сколько единиц и сколько дней нужно, чтобы поймать эффект `effect`.

    Относительный эффект переводится в абсолютный по базовому значению: продакт
    говорит «хочу +5 %», а формуле нужен сдвиг доли или среднего.
    """
    design = design or Design()
    shares = shares_of(design)
    # Базовое значение проверяется раньше эффекта: у доли вне (0, 1) ошибка
    # именно в нём, и относительный эффект от нуля всё равно нулевой.
    if metric_type == "proportion" and not 0 < baseline.value < 1:
        raise ConflictError("power_needs_baseline")
    if effect <= 0:
        raise ConflictError("power_needs_effect")

    mde_absolute = effect * baseline.value if effect_kind is EffectKind.RELATIVE else effect
    if mde_absolute <= 0:
        raise ConflictError("power_needs_effect")

    # Несколько вариантов — несколько сравнений с контролем. Поправка Бонферрони
    # честнее, чем молча считать по одному сравнению: иначе обещанная мощность
    # не та, что получится.
    comparisons = len(shares) - 1
    alpha_per_comparison = design.alpha / comparisons

    equal = _per_group(
        metric_type=metric_type,
        baseline=baseline,
        mde_absolute=mde_absolute,
        alpha=alpha_per_comparison,
        power=design.power,
    )
    total = _total_for_shares(equal, shares)
    sample_per_group = math.ceil(total * min(shares))

    days: int | None = None
    if baseline.units_per_day is not None:
        if baseline.units_per_day <= 0:
            raise ConflictError("power_needs_traffic")
        days = min(math.ceil(total / baseline.units_per_day), MAX_DAYS)

    return Estimate(
        metric_type=metric_type,
        baseline=baseline.value,
        mde_absolute=mde_absolute,
        mde_relative=mde_absolute / baseline.value if baseline.value else None,
        alpha=design.alpha,
        power=design.power,
        comparisons=comparisons,
        alpha_per_comparison=alpha_per_comparison,
        sample_per_group=sample_per_group,
        sample_total=total,
        days=days,
        units_per_day=baseline.units_per_day,
        shares=shares,
    )


def mde_for_days(
    *,
    metric_type: str,
    baseline: Baseline,
    days: int,
    design: Design | None = None,
    tolerance: float = 1e-4,
) -> Estimate:
    """Обратная задача (S8): какой эффект поймаем за `days` дней.

    Решается подбором: размер выборки монотонно убывает с ростом эффекта,
    поэтому двоичный поиск по эффекту даёт ответ за два десятка шагов и не
    зависит от того, какая формула стоит за `estimate`.
    """
    design = design or Design()
    if baseline.units_per_day is None or baseline.units_per_day <= 0:
        raise ConflictError("power_needs_traffic")
    if days <= 0:
        raise ConflictError("power_needs_traffic")

    budget = baseline.units_per_day * days
    low, high = tolerance, _upper_effect(metric_type, baseline)
    if _sample_for(metric_type, baseline, high, design) > budget:
        # Даже грубый эффект не ловится за этот срок: честно отдаём его как
        # границу, а не выдумываем число меньше.
        return estimate(
            metric_type=metric_type,
            baseline=baseline,
            effect=high,
            effect_kind=EffectKind.ABSOLUTE,
            design=design,
        )

    for _ in range(60):
        middle = (low + high) / 2
        if _sample_for(metric_type, baseline, middle, design) > budget:
            low = middle
        else:
            high = middle
        if high - low < tolerance:
            break

    return estimate(
        metric_type=metric_type,
        baseline=baseline,
        effect=high,
        effect_kind=EffectKind.ABSOLUTE,
        design=design,
    )


def _sample_for(metric_type: str, baseline: Baseline, mde_absolute: float, design: Design) -> int:
    shares = shares_of(design)
    equal = _per_group(
        metric_type=metric_type,
        baseline=baseline,
        mde_absolute=mde_absolute,
        alpha=design.alpha / (len(shares) - 1),
        power=design.power,
    )
    return _total_for_shares(equal, shares)


def _upper_effect(metric_type: str, baseline: Baseline) -> float:
    """Потолок поиска: больше него эффект уже не «минимальный заметный»."""
    if metric_type == "proportion":
        # Дальше доли не уйти: 0.99 вместо 1 — чтобы остаться в (0, 1).
        return max(min(0.99 - baseline.value, baseline.value), 0.01)
    spread = baseline.std if baseline.std else abs(baseline.value) or 1.0
    return 5 * spread


def _per_group(
    *, metric_type: str, baseline: Baseline, mde_absolute: float, alpha: float, power: float
) -> int:
    """Размер группы при равных долях — прямо из `abex`."""
    if metric_type == "proportion":
        if not 0 < baseline.value < 1:
            raise ConflictError("power_needs_baseline")
        # Эффект не должен выводить долю за границы: формула требует (0, 1).
        if baseline.value + mde_absolute >= 1:
            raise ConflictError("power_needs_effect")
        result = sample_size_proportion(
            baseline_rate=baseline.value, mde_abs=mde_absolute, alpha=alpha, power=power
        )
    else:
        # Среднее и отношение считаются через разброс: у отношения он приходит
        # из дельта-метода на этапе 7, а на дизайне его даёт аналитик.
        if baseline.std is None or baseline.std <= 0:
            raise ConflictError("power_needs_std")
        result = sample_size_mean(std=baseline.std, mde_abs=mde_absolute, alpha=alpha, power=power)
    return int(result.sample_size_per_group)


def _total_for_shares(per_group_equal: int, shares: tuple[float, ...]) -> int:
    """Общий размер при неравных долях.

    При равных долях это просто сумма групп. При неравных сравнение контроля с
    вариантом теряет мощность, и её возвращает условие на гармоническое
    среднее: 1/n_control + 1/n_variant = 2/n_equal. Берётся худшая пара —
    контроль с самым маленьким вариантом.
    """
    control = shares[0]
    smallest = min(shares[1:])
    total = per_group_equal / 2 * (1 / control + 1 / smallest)
    return math.ceil(max(total, per_group_equal * len(shares)))
