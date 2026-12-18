"""`verdict eval`: сценарии для живой модели и разбор их итогов (tech-spec 5.5).

Саму модель отсюда не зовут: это стоило бы денег и шло бы по-разному каждый
раз. Проверяется то, что можно проверить без неё — что сценарии в репозитории
читаются, что границы поведения разбираются верно и что на фиктивном
провайдере команда отказывается работать.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from verdict import admin
from verdict.modules.assistant import eval as design_eval

pytestmark = pytest.mark.stage_4


def test_every_scenario_in_the_repository_is_readable() -> None:
    scenarios = design_eval.load(design_eval.SCENARIOS)

    assert scenarios, "сценариев для живой модели нет"
    assert all(scenario.says for scenario in scenarios)
    # Исход сценария — один из исходов цикла: опечатка в нём сделала бы
    # прогон вечно зелёным.
    from verdict.modules.assistant.loop import Outcome

    allowed = {outcome.value for outcome in Outcome}
    assert all(scenario.expect.outcome in allowed for scenario in scenarios)


def test_a_scenario_with_an_unknown_field_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text(json.dumps({"name": "x", "says": ["hi"], "step": 1}), encoding="utf-8")

    with pytest.raises(ValueError, match="step"):
        design_eval.load(tmp_path)


def test_the_expectations_name_what_went_wrong() -> None:
    expect = design_eval.Expect(
        outcome="question",
        tools=["ask_user", "search_metrics"],
        forbidden_tools=["run_query"],
        answers=["expected_effect"],
    )

    problems = design_eval._problems(
        expect, outcome="answered", tools=["search_metrics", "run_query"], answers=[]
    )

    assert problems == [
        "исход answered, ждали question",
        "не позвала инструменты: ask_user",
        "позвала лишнее: run_query",
        "не записала ответы: expected_effect",
    ]


def test_behaviour_within_the_limits_has_no_problems() -> None:
    expect = design_eval.Expect(outcome="answered", tools=["compute_power"])

    assert (
        design_eval._problems(expect, outcome="answered", tools=["compute_power"], answers=[]) == []
    )


def test_the_report_shows_every_scenario_and_counts_failures() -> None:
    results = [
        design_eval.Outcome(
            scenario="спрашивает",
            ok=True,
            outcome="question",
            tools=["ask_user"],
            answers=[],
            seconds=2.5,
        ),
        design_eval.Outcome(
            scenario="считает кодом",
            ok=False,
            outcome="answered",
            tools=[],
            answers=[],
            seconds=4.0,
            problems=["не позвала инструменты: compute_power"],
        ),
    ]

    text = design_eval.report(results)

    assert "ok   спрашивает" in text
    assert "FAIL считает кодом" in text
    assert "не позвала инструменты: compute_power" in text
    assert "сценариев 2, не прошли 1" in text
    assert design_eval.summary(results) == {"total": 2, "failed": 1}

    machine = json.loads(design_eval.report(results, as_json=True))
    assert [item["ok"] for item in machine] == [True, False]


async def test_eval_refuses_to_run_on_the_fake_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Записанные ответы проверяет pytest; эта команда — про настоящую модель."""
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from verdict.config import get_settings

    get_settings.cache_clear()

    code = await admin.run_eval(directory=None, as_json=False)

    get_settings.cache_clear()
    assert code == 2


async def test_eval_says_when_a_folder_has_no_scenarios(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_MODEL", "claude-x")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    from verdict.config import get_settings

    get_settings.cache_clear()

    code = await admin.run_eval(directory=tmp_path, as_json=False)

    get_settings.cache_clear()
    assert code == 2
    assert "no scenarios" in capsys.readouterr().out
