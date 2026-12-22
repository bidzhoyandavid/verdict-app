"""Конвейер расчёта по плану: данные → проверки → эффекты → сегменты → вердикт.

Чистая функция: таблицы метрик и замороженная версия плана на входе, шаги,
вопросы и результат на выходе. Строки таблиц наружу не выходят — только
числа и значения срезов.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from verdict.modules.analysis import query
from verdict.modules.analysis.comparisons import Correction, Role
from verdict.modules.analysis.domain import checks, distribution, dynamics, effects
from verdict.modules.analysis.domain.verdict import decide, outcome
from verdict.modules.analysis.power import DEFAULT_ALPHA

Step = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True, slots=True)
class Plan:
    """Что конвейер берёт из замороженной версии плана."""

    analysis: dict[str, Any]
    control: str
    segments: list[str]
    shares: tuple[float, ...]
    planned_per_group: int | None
    directions: dict[str, str]
    stopped_early: bool = False
    # Отклонения из инструкций (15.5), уже подтверждённые: те, что меняют
    # таблицы, а не запрос — исключить значения среза, правило выбросов.
    instructions: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class Outcome:
    questions: list[dict[str, Any]]
    results: dict[str, Any]


def run(frames: dict[str, pd.DataFrame], plan: Plan, step: Step) -> Outcome:
    analysis = plan.analysis
    alpha = float(analysis.get("alpha") or DEFAULT_ALPHA)
    metrics = [metric for metric in analysis["metrics"] if metric["metric_id"] in frames]
    primary = next((m for m in metrics if m["role"] == Role.PRIMARY), None)
    if primary is None:
        raise checks.DataProblem("analysis_no_primary_data")

    findings = checks.Findings()
    types = {metric["metric_id"]: metric["metric_type"] for metric in metrics}
    # Строки по дням (ADR-0006) — в строку на единицу: всё ниже считается по единице.
    splits = {
        metric_id: dynamics.split(frame, metric_type=types[metric_id])
        for metric_id, frame in frames.items()
        if metric_id in types
    }
    prepared = {
        metric_id: _instructions(checks.normalise(split.units), plan.instructions, plan.segments)
        for metric_id, split in splits.items()
    }

    # Деление групп — по назначениям, они у всех метрик общие: проверяем по главной.
    _, order = checks.split(
        prepared[primary["metric_id"]],
        control=plan.control,
        variants=int(analysis.get("variants") or 2),
        shares=plan.shares,
        findings=findings,
    )
    checks.sample(
        findings.facts["groups"], planned_per_group=plan.planned_per_group, findings=findings
    )
    treatments = order[1:]
    filled: dict[str, pd.DataFrame] = {}
    for metric in metrics:
        metric_id = metric["metric_id"]
        frame = prepared[metric_id]
        frame = frame[frame[query.SEEN].fillna(1) <= 1]
        frame, facts = checks.fill(frame, metric_type=metric["metric_type"])
        findings.facts.setdefault("nulls", {})[metric_id] = facts
        checks.nulls(metric_id, facts, findings)
        filled[metric_id] = frame
    step("checks", {**findings.facts, "questions": [q["code"] for q in findings.questions]})

    corrections = analysis.get("corrections") or {}
    per_metric = int(analysis.get("comparisons_per_metric") or len(treatments))
    listed: list[dict[str, Any]] = []
    by_role: dict[str, list[dict[str, Any]]] = {}
    for metric in metrics:
        frame = filled[metric["metric_id"]]
        frame, upper = _outlier_rule(frame, metric, plan.instructions)
        correction = corrections.get(metric["role"], Correction.NONE.value)
        level = effects.ci_alpha(alpha, correction, per_metric)
        rows = [
            {
                "variant": name,
                **effects.compare(
                    frame,
                    method=metric["method"],
                    control=plan.control,
                    treatment=name,
                    alpha=level,
                ),
                "ci_level": 1 - level,
            }
            for name in treatments
        ]
        by_role.setdefault(metric["role"], []).extend(rows)
        listed.append(
            {
                **metric,
                "direction": plan.directions.get(metric["metric_id"], "up"),
                "correction": correction,
                "outliers": effects.outliers(frame, metric_type=metric["metric_type"]),
                "comparisons": rows,
                "distribution": distribution.histogram(
                    frame, metric_type=metric["metric_type"], groups=[plan.control, *treatments]
                ),
                "dynamics": dynamics.compute(
                    splits[metric["metric_id"]].days,
                    frame,
                    metric_type=metric["metric_type"],
                    method=metric["method"],
                    control=plan.control,
                    treatments=treatments,
                    alpha=level,
                    upper=upper,
                ),
            }
        )
    for role, rows in by_role.items():
        effects.adjust(rows, correction=corrections.get(role, Correction.NONE.value), alpha=alpha)
    for metric in listed:
        for row in metric["comparisons"]:
            row["outcome"] = outcome(row, metric["direction"]).value
    step("effects", {"metrics": len(listed), "comparisons": sum(len(r) for r in by_role.values())})

    segment_reports: list[dict[str, Any]] = []
    columns = [(name, query.segment_column(index)) for index, name in enumerate(plan.segments)]
    if columns:
        for name in treatments:
            segment_reports += effects.segments(
                filled[primary["metric_id"]],
                metric_type=primary["metric_type"],
                columns=columns,
                control=plan.control,
                treatment=name,
                alpha=alpha,
            )
    step("segments", {"reports": len(segment_reports)})

    codes = {deviation["code"] for deviation in findings.deviations}
    if plan.stopped_early:
        codes.add("stopped_early")
    caveats = sorted(codes)
    sample = findings.facts.get("sample") or {}
    reached = sample.get("reached")
    powered = reached is None or reached >= checks.SAMPLE_SHORT
    verdict = decide(listed, variants=treatments, powered=powered, caveats=caveats)
    step("verdict", {"code": verdict["code"]})

    return Outcome(
        questions=findings.questions,
        results={
            "alpha": alpha,
            "control": plan.control,
            "variants": treatments,
            "groups": findings.facts["groups"],
            "checks": {
                key: findings.facts[key]
                for key in ("srm", "overlap", "sample", "nulls")
                if key in findings.facts
            },
            "deviations": findings.deviations,
            "metrics": listed,
            "segments": segment_reports,
            "verdict": verdict,
        },
    )


def _instructions(
    frame: pd.DataFrame, instructions: list[dict[str, Any]], segments: list[str]
) -> pd.DataFrame:
    """Исключить значения среза — до всех проверок: так считает и мощность (шаг 6)."""
    for item in instructions:
        if item.get("type") != "exclude_segment_values" or item.get("segment") not in segments:
            continue
        column = query.segment_column(segments.index(item["segment"]))
        if column in frame:
            values = {str(value) for value in item.get("values") or ()}
            frame = frame[~frame[column].astype("string").isin(values)]
    return frame


def _outlier_rule(
    frame: pd.DataFrame, metric: dict[str, Any], instructions: list[dict[str, Any]]
) -> tuple[pd.DataFrame, float | None]:
    """Подтверждённое правило выбросов: обрезать сверху по квантилю обеих групп сразу.

    Порог — по объединённым группам: свой порог у каждой группы обрезал бы
    сам эффект. Порог возвращается: им же обрезается накопленная динамика.
    """
    rule = next(
        (
            item
            for item in instructions
            if item.get("type") == "outliers"
            and item.get("metric_id") in (None, metric["metric_id"])
        ),
        None,
    )
    if rule is None or metric["metric_type"] == "proportion":
        return frame, None
    column = "numerator" if metric["metric_type"] == "ratio" else "value"
    upper = float(frame[column].quantile(float(rule.get("upper_q", 0.99))))
    return frame.assign(**{column: frame[column].clip(upper=upper)}), upper
