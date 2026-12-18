"""`verdict eval` — те же сценарии дизайна, но на живой модели (tech-spec 5.5).

Записанные диалоги (`tests/golden/design`) проверяют наш код: шаг, протокол,
границы. Они ничего не говорят о том, ведёт ли себя настоящая модель так же.
Эта команда проигрывает сценарии по настроенному провайдеру и печатает, где
модель вышла за границы: решила вместо того, чтобы спросить, сосчитала выборку
в уме вместо `compute_power`, написала план мимо каталога.

Ожидания нарочно грубые. К цели модель вправе идти своим путём — проверяются
границы, а не дословный ответ: совпадение слово в слово от модели требовать
бессмысленно, а отказ спрашивать или счёт в уме ломают продукт.

Прогон заводит отдельную компанию с синтетическим каталогом и в конце закрывает
ей доступ: трогать компанию клиента ради проверки модели нельзя, а стирать
данные команда не умеет — разговоры и вызовы модели остаются для разбора.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.config import Settings
from verdict.modules.assistant import service as assistant
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft
from verdict.modules.llm.errors import LLMError
from verdict.modules.org import service as org
from verdict.modules.org.models import CompanyStatus, Locale, Role, User, UserStatus
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus

SCENARIOS = Path(__file__).resolve().parents[3] / "tests" / "golden" / "live"

# Метрика и команда временной компании: синтетические, как и всё в прогоне.
METRIC_NAME = "Конверсия в заказ"
METRIC_DEFINITION = "Доля пользователей, сделавших заказ за период"


class Expect(BaseModel):
    """Границы поведения: что модель обязана сделать и чего делать не должна."""

    model_config = ConfigDict(extra="forbid")

    outcome: str = "answered"
    tools: list[str] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    answers: list[str] = Field(default_factory=list)


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    says: list[str]
    expect: Expect = Expect()


@dataclass(slots=True)
class Outcome:
    """Итог одного сценария: что увидел человек и чем это разошлось с ожиданием."""

    scenario: str
    ok: bool
    outcome: str
    tools: list[str]
    answers: list[str]
    seconds: float
    text: str = ""
    problems: list[str] = field(default_factory=list)


def load(directory: Path) -> list[Scenario]:
    """Сценарии из папки, по имени файла — чтобы отчёт был одинакового порядка."""
    found = sorted(path for path in directory.glob("*.json"))
    return [Scenario.model_validate_json(path.read_text(encoding="utf-8")) for path in found]


async def run_scenario(
    sessions: async_sessionmaker[AsyncSession],
    *,
    scenario: Scenario,
    settings: Settings,
    company_id: uuid.UUID,
    author: User,
    metric_id: uuid.UUID,
    team_id: uuid.UUID,
) -> Outcome:
    """Проиграть сценарий на своём тесте: разговоры сценариев не мешают друг другу."""
    started = time.monotonic()
    tools: list[str] = []
    outcome = ""
    text = ""

    async with sessions() as session, session.begin():
        test = await tests.create_test(
            session,
            company_id=company_id,
            actor_id=author.id,
            draft=tests.TestDraft(
                name=f"{scenario.name} {uuid.uuid4().hex[:6]}",
                team_id=team_id,
                # Форма для дизайна заполнена (T2): без неё тест туда не пустят.
                change=scenario.name,
                hypothesis="Проверяем поведение ассистента",
                audience="",
                primary_metric_id=metric_id,
            ),
            status=TestStatus.DESIGN,
        )
        test_id = test.id

    for says in scenario.says:
        async with sessions() as session, session.begin():
            await assistant.send_message(
                session,
                company_id=company_id,
                test_id=test_id,
                actor_id=author.id,
                text=says,
            )
        async with sessions() as session, session.begin():
            try:
                result = await assistant.advance(
                    session,
                    sessions,
                    request=assistant.StepRequest(
                        company_id=company_id,
                        test_id=test_id,
                        actor_id=author.id,
                        locale="ru",
                    ),
                    settings=settings,
                )
            except LLMError as error:
                return Outcome(
                    scenario=scenario.name,
                    ok=False,
                    outcome="failed",
                    tools=tools,
                    answers=[],
                    seconds=time.monotonic() - started,
                    problems=[f"провайдер отказал: {error.code} ({error.detail})"],
                )
        tools.extend(result.tool_calls)
        outcome = result.outcome
        text = result.text or result.question_field

    async with sessions() as session:
        latest = await tests.latest_plan_version(session, company_id=company_id, test_id=test_id)
    answers = sorted((latest.answers or {}) if latest else {})

    problems = _problems(scenario.expect, outcome=outcome, tools=tools, answers=answers)
    return Outcome(
        scenario=scenario.name,
        ok=not problems,
        outcome=outcome,
        tools=sorted(set(tools)),
        answers=answers,
        seconds=time.monotonic() - started,
        text=text,
        problems=problems,
    )


def _problems(
    expect: Expect, *, outcome: str, tools: Sequence[str], answers: Sequence[str]
) -> list[str]:
    called = set(tools)
    found: list[str] = []
    if outcome != expect.outcome:
        found.append(f"исход {outcome}, ждали {expect.outcome}")
    missing = [name for name in expect.tools if name not in called]
    if missing:
        found.append(f"не позвала инструменты: {', '.join(missing)}")
    extra = [name for name in expect.forbidden_tools if name in called]
    if extra:
        found.append(f"позвала лишнее: {', '.join(extra)}")
    absent = [name for name in expect.answers if name not in set(answers)]
    if absent:
        found.append(f"не записала ответы: {', '.join(absent)}")
    return found


async def prepare(
    sessions: async_sessionmaker[AsyncSession], *, name: str
) -> tuple[uuid.UUID, User, uuid.UUID, uuid.UUID]:
    """Временная компания: владелец, команда и одна метрика в каталоге."""
    async with sessions() as session, session.begin():
        created = await org.create_company(
            session,
            name=name,
            owner_email=f"eval-{uuid.uuid4().hex[:8]}@verdict.local",
            owner_name="Eval",
            locale=Locale.RU,
        )
        company_id = created.company.id
        owner = created.owner
        # Владелец прогона входит сразу: приглашение тут некому принимать.
        owner.status = UserStatus.ACTIVE
        owner.role = Role.OWNER

        team = await org.create_team(
            session,
            company_id=company_id,
            name="Eval",
            description="",
            approver_ids=[],
            actor_id=owner.id,
        )
        metric = await catalog.create_metric(
            session,
            company_id=company_id,
            actor_id=owner.id,
            draft=MetricDraft(
                name=METRIC_NAME,
                unit=MetricUnit.USER,
                metric_type=MetricType.PROPORTION,
                direction=MetricDirection.UP,
                definition=METRIC_DEFINITION,
                aliases=["CR"],
            ),
        )
        return company_id, owner, metric.id, team.id


async def close(sessions: async_sessionmaker[AsyncSession], *, name: str) -> None:
    """Закрыть доступ временной компании: прогон кончился, данные остаются."""
    async with sessions() as session, session.begin():
        await org.set_company_status(session, name=name, status=CompanyStatus.DISABLED)


def report(results: Sequence[Outcome], *, as_json: bool = False) -> str:
    """Отчёт для человека или для машины: второй удобно складывать в артефакт CI."""
    if as_json:
        return json.dumps(
            [
                {
                    "scenario": item.scenario,
                    "ok": item.ok,
                    "outcome": item.outcome,
                    "tools": item.tools,
                    "answers": item.answers,
                    "seconds": round(item.seconds, 1),
                    "problems": item.problems,
                }
                for item in results
            ],
            ensure_ascii=False,
            indent=2,
        )

    lines: list[str] = []
    for item in results:
        mark = "ok  " if item.ok else "FAIL"
        lines.append(f"{mark} {item.scenario} — {item.outcome}, {item.seconds:.1f} s")
        if item.tools:
            lines.append(f"     инструменты: {', '.join(item.tools)}")
        for problem in item.problems:
            lines.append(f"     {problem}")
    failed = sum(1 for item in results if not item.ok)
    lines.append(f"\nсценариев {len(results)}, не прошли {failed}")
    return "\n".join(lines)


def summary(results: Sequence[Outcome]) -> dict[str, Any]:
    return {
        "total": len(results),
        "failed": sum(1 for item in results if not item.ok),
    }
