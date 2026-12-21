"""Шаги прогона анализа: что экран S11 показывает, пока идёт расчёт (F9).

В шагах — только числа и коды, строк данных там нет.
"""

from __future__ import annotations

from typing import Any

from verdict.modules.analysis.models import AnalysisRun


class StepStatus:
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


def record(run: AnalysisRun, name: str, status: str, details: dict[str, Any] | None = None) -> None:
    """Записать шаг заново списком: JSONB меняется присваиванием, не мутацией."""
    steps = [step for step in run.steps if step["name"] != name]
    steps.append({"name": name, "status": status, "details": details or {}})
    run.steps = steps


def fail_running(run: AnalysisRun) -> None:
    run.steps = [
        {**step, "status": StepStatus.FAILED} if step["status"] == StepStatus.RUNNING else step
        for step in run.steps
    ]
