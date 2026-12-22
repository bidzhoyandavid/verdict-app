"""Проверки данных перед расчётом: пропуски, деление групп, единицы в двух
группах, набор выборки (ТЗ V3).

Каждая проверка возвращает факты и, если данные расходятся с планом, вопрос.
Вопрос задаёт код, а не модель: у него закрытый список кодов и ответов
«продолжить с отметкой отклонения» или «остановить анализ». Что считать при
«продолжить», решено заранее и не зависит от ответа — поэтому конвейер
считает всё сразу, а ответ только открывает результат или закрывает прогон.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import pandas as pd
from abex.design.srm import check_srm

from verdict.modules.analysis import query
from verdict.modules.analysis.domain.numbers import clean

# Строже, чем порог метрики: ложная тревога SRM ставит под сомнение весь тест.
SRM_ALPHA = 0.001
# Почти все единицы без значения — это не «никто не купил», а SQL метрики и
# назначения про разные единицы (другой тип ключа, другая таблица).
NULLS_HIGH = 0.95
# Единицы в двух группах исключаются всегда; спрашиваем, когда их заметно.
OVERLAP_HIGH = 0.01
# Набор считается недобранным, если в группе меньше 90% расчётной выборки:
# мелкий недобор теряет мощность в пределах шума, крупный — меняет вывод.
SAMPLE_SHORT = 0.9


class QuestionCode(StrEnum):
    VARIANTS_MISMATCH = "variants_mismatch"
    SRM = "srm"
    OVERLAP = "overlap"
    UNDERSAMPLED = "undersampled"
    NULLS_HIGH = "nulls_high"


class Answer(StrEnum):
    CONTINUE = "continue"
    STOP = "stop"


class DataProblem(Exception):
    """Данные, по которым считать нечего: не вопрос, а отказ прогона."""

    def __init__(self, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


@dataclass(slots=True)
class Findings:
    facts: dict[str, Any] = field(default_factory=dict)
    questions: list[dict[str, Any]] = field(default_factory=list)
    # Отклонения данных от плана: попадают в результат при любом ответе.
    deviations: list[dict[str, Any]] = field(default_factory=list)

    def ask(self, code: QuestionCode, facts: dict[str, Any]) -> None:
        self.questions.append(
            {
                "id": code.value,
                "code": code.value,
                "facts": facts,
                "options": [Answer.CONTINUE.value, Answer.STOP.value],
                "answer": None,
            }
        )
        self.deviations.append({"code": code.value, **facts})


def normalise(frame: pd.DataFrame) -> pd.DataFrame:
    """Вариант — строкой: в файле он бывает числом, в плане — всегда текст."""
    frame = frame.copy()
    frame[query.VARIANT] = frame[query.VARIANT].astype("string")
    return frame[frame[query.VARIANT].notna()]


def split(
    frame: pd.DataFrame,
    *,
    control: str,
    variants: int,
    shares: tuple[float, ...],
    findings: Findings,
) -> tuple[pd.DataFrame, list[str]]:
    """Деление групп: варианты, единицы в двух группах, SRM.

    Возвращает таблицу без единиц в двух группах и варианты для сравнения в
    порядке «контроль, остальные по имени».
    """
    observed = sorted(str(name) for name in frame[query.VARIANT].unique())
    if control not in observed:
        raise DataProblem("analysis_control_missing", {"variants": observed[:20]})
    others = [name for name in observed if name != control]
    if not others:
        raise DataProblem("analysis_one_variant", {"variants": observed})
    if len(observed) != variants:
        findings.ask(
            QuestionCode.VARIANTS_MISMATCH,
            {"planned": variants, "observed": len(observed), "variants": observed[:20]},
        )

    seen = frame[query.SEEN].fillna(1)
    overlap = int((seen > 1).sum())
    share = overlap / len(frame) if len(frame) else 0.0
    findings.facts["overlap"] = {"units": overlap, "share": clean(share)}
    if overlap:
        # Единица в двух группах получила обе версии: её нельзя честно отнести
        # ни к одной, и план это решает — исключить. Спрашиваем, когда их много.
        frame = frame[seen <= 1]
        if share > OVERLAP_HIGH:
            findings.ask(QuestionCode.OVERLAP, {"units": overlap, "share": clean(share)})
        else:
            findings.deviations.append(
                {"code": QuestionCode.OVERLAP.value, "units": overlap, "share": clean(share)}
            )

    order = [control, *others]
    counts = {name: int((frame[query.VARIANT] == name).sum()) for name in order}
    expected = _expected(order, shares)
    result = check_srm(counts, expected_ratios=expected, alpha=SRM_ALPHA)
    findings.facts["groups"] = counts
    findings.facts["srm"] = {
        "expected": expected,
        "p_value": clean(result.p_value),
        "chi2": clean(result.chi2_stat),
        "alpha": SRM_ALPHA,
        "has_srm": bool(result.has_srm),
    }
    if result.has_srm:
        findings.ask(
            QuestionCode.SRM,
            {"groups": counts, "expected": expected, "p_value": clean(result.p_value)},
        )
    return frame, order


def _expected(order: list[str], shares: tuple[float, ...]) -> dict[str, float]:
    """Ожидаемые доли по плану: контроль — первая доля, остальные — по порядку имён.

    План хранит доли списком без имён; так их читает и предрасчёт. Если долей
    в плане столько же, сколько вариантов в данных, — по ним, иначе поровну:
    расхождение числа вариантов уже стало вопросом.
    """
    if len(shares) == len(order) and sum(shares) > 0:
        total = sum(shares)
        return {name: share / total for name, share in zip(order, shares, strict=True)}
    return {name: 1 / len(order) for name in order}


def sample(counts: dict[str, int], *, planned_per_group: int | None, findings: Findings) -> None:
    """Набор выборки против предрасчёта: недобор — вопрос и отметка в выводе."""
    if not planned_per_group:
        findings.facts["sample"] = {"planned_per_group": None, "reached": None}
        return
    smallest = min(counts.values())
    reached = smallest / planned_per_group
    findings.facts["sample"] = {
        "planned_per_group": planned_per_group,
        "smallest_group": smallest,
        "reached": clean(reached),
    }
    if reached < SAMPLE_SHORT:
        findings.ask(
            QuestionCode.UNDERSAMPLED,
            {
                "planned_per_group": planned_per_group,
                "smallest_group": smallest,
                "reached": clean(reached),
            },
        )


def fill(frame: pd.DataFrame, *, metric_type: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Пропуски метрики по правилу плана: единица без событий — ноль.

    Доля и среднее считаются на каждую единицу из назначений, поэтому пустое
    значение — ноль. У отношения единица без знаменателя (или с нулевым) в
    отношение не входит: делить на неё нечего.
    """
    frame = frame.copy()
    if metric_type == "ratio":
        empty = frame["denominator"].isna() | (frame["denominator"] == 0)
        share = float(empty.mean()) if len(frame) else 0.0
        frame = frame[~empty]
        frame["numerator"] = pd.to_numeric(frame["numerator"]).fillna(0).astype(float)
        frame["denominator"] = pd.to_numeric(frame["denominator"]).astype(float)
        return frame, {
            "rule": "drop_without_denominator",
            "units": int(empty.sum()),
            "share": clean(share),
        }
    empty = frame["value"].isna()
    share = float(empty.mean()) if len(frame) else 0.0
    frame["value"] = pd.to_numeric(frame["value"]).fillna(0).astype(float)
    return frame, {"rule": "zero", "units": int(empty.sum()), "share": clean(share)}


def nulls(metric_id: str, facts: dict[str, Any], findings: Findings) -> None:
    share = facts.get("share") or 0.0
    if share > NULLS_HIGH:
        findings.ask(
            QuestionCode.NULLS_HIGH,
            {"metric_id": metric_id, "share": clean(share)},
        )
        # Вопрос про метрику, а не про тест: у разных метрик — свой.
        findings.questions[-1]["id"] = f"{QuestionCode.NULLS_HIGH.value}:{metric_id}"
