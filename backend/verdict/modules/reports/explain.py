"""Что отчёт говорит о методе и проверках — кодами, тексты рисует фронт.

Код здесь только решает, *что* показать: какой метод и почему, какие проверки
прошли и где отклонение. «Почему важно» и формула каждой проверки — тексты
экрана по этим кодам (S12b): у них два языка, и менять их — дело фронта.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from verdict.modules.analysis.comparisons import Correction, Method


class CheckStatus(StrEnum):
    OK = "ok"
    WARNING = "warning"
    # Проверку нечем сделать: в данных нет того, что ей нужно.
    UNAVAILABLE = "unavailable"


# Метод записан в плане по типу метрики (`comparisons.py`): причина — тип.
_METHOD_REASON = {
    Method.Z_TEST.value: "proportion",
    Method.WELCH_T.value: "mean",
    Method.DELTA.value: "ratio",
}


def method(metric: dict[str, Any]) -> dict[str, Any]:
    correction = metric.get("correction") or Correction.NONE.value
    return {
        "method": metric["method"],
        "reason": _METHOD_REASON.get(metric["method"], metric["metric_type"]),
        "correction": correction,
        # Поправка нужна, когда у метрики больше одного сравнения или главных
        # метрик несколько: иначе ложные срабатывания копятся.
        "correction_reason": None if correction == Correction.NONE else "several_comparisons",
    }


def checks(results: dict[str, Any]) -> list[dict[str, Any]]:
    """Вкладка «Проверки»: SRM, единицы в двух группах, пропуски, выбросы,
    выборка и мощность, баланс до теста."""
    facts = results.get("checks") or {}
    flagged = {item["code"] for item in results.get("deviations") or ()}
    found: list[dict[str, Any]] = []

    srm = facts.get("srm")
    if srm is not None:
        found.append(
            {
                "code": "srm",
                "status": CheckStatus.WARNING if srm.get("has_srm") else CheckStatus.OK,
                "facts": {**srm, "groups": results.get("groups") or {}},
            }
        )
    overlap = facts.get("overlap")
    if overlap is not None:
        found.append(
            {
                "code": "overlap",
                "status": CheckStatus.WARNING if "overlap" in flagged else CheckStatus.OK,
                "facts": overlap,
            }
        )
    nulls_high = {
        item.get("metric_id")
        for item in results.get("deviations") or ()
        if item["code"] == "nulls_high"
    }
    for metric_id, item in (facts.get("nulls") or {}).items():
        found.append(
            {
                "code": "nulls",
                "metric_id": metric_id,
                "status": CheckStatus.WARNING if metric_id in nulls_high else CheckStatus.OK,
                "facts": item,
            }
        )
    for metric in results.get("metrics") or ():
        outliers = metric.get("outliers")
        if outliers is None:
            continue
        found.append(
            {
                "code": "outliers",
                "metric_id": metric["metric_id"],
                # Выбросы только показываются: обрабатывает их правило из инструкций.
                "status": CheckStatus.WARNING if outliers.get("units") else CheckStatus.OK,
                "facts": outliers,
            }
        )
    sample = facts.get("sample")
    if sample is not None:
        if sample.get("planned_per_group") is None:
            status = CheckStatus.UNAVAILABLE
        else:
            status = CheckStatus.WARNING if "undersampled" in flagged else CheckStatus.OK
        found.append({"code": "sample", "status": status, "facts": sample})
    # Балансу до теста нужен период до запуска, а запрос анализа берёт только
    # период теста: проверка честно помечена как недоступная.
    found.append(
        {"code": "balance", "status": CheckStatus.UNAVAILABLE, "facts": {"reason": "no_pre_period"}}
    )
    return found
