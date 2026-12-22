"""Решение команды (S14; этап 8, шаг 5; V8, правило 15.3).

Решают после одобрения вывода: автор, аналитик или владелец (раздел 16), с
обоснованием и по анализу, чей вывод одобрен.

- **Выкатить / не выкатывать** → `decided`, письмо автору и проверявшему вывод.
- **Продлить** → новая версия плана с длинным сроком на повторное одобрение
  (15.3). Тест ждёт в «Вывод готов»; одобрят — снова «Идёт» (ADR-0008), откажут —
  решают заново. Аналитик, который сам вправе одобрять, подписывает сразу.
- **«Выкатить» после досрочной остановки** — только решением аналитика: либо
  он одобрил вывод «выкатывать» с явным подтверждением (шаг 4), либо решает сам.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, ForbiddenError, register_messages
from verdict.modules.analysis import conclusion, extra, service
from verdict.modules.analysis.models import AnalysisRun
from verdict.modules.org import service as org
from verdict.modules.org.models import User
from verdict.modules.org.permissions import Permission, can
from verdict.modules.tests import decisions, launch, letters, transitions
from verdict.modules.tests.models import (
    ApprovalDecision,
    DecisionKind,
    Test,
    TestDecision,
    TestPlanVersion,
    TestStatus,
)

register_messages(
    {
        "decision_not_due": {
            "ru": "Решение принимают, когда вывод одобрен.",
            "en": "The decision is made once the conclusion is approved.",
        },
        "decision_reason_required": {
            "ru": "Напишите обоснование решения.",
            "en": "Give the reasoning for the decision.",
        },
        "decision_extend_days_required": {
            "ru": "Для продления укажите новый срок теста в днях.",
            "en": "To extend, give the new duration of the test in days.",
        },
        "decision_early_ship": {
            "ru": "Тест остановлен досрочно: «выкатить» решает аналитик.",
            "en": "The test was stopped early: shipping is the analyst's decision.",
        },
    }
)


@dataclass(frozen=True, slots=True)
class Standing:
    """Решение для конкретного человека (S14): можно ли и что ограничено."""

    can_decide: bool
    # «Выкатить» закрыто: досрочная остановка, а аналитик «выкатывать» не решал.
    ship_needs_analyst: bool
    duration_days: int | None
    # Продление ждёт повторного одобрения: решать снова — после ответа.
    extension_pending: bool


async def standing(session: AsyncSession, *, test: Test, actor: User) -> Standing:
    pending = await launch.pending_change(session, test=test)
    run = await extra.latest_analysis(session, company_id=test.company_id, test_id=test.id)
    version = await _plan(session, test=test)
    return Standing(
        can_decide=(
            TestStatus(test.status) is TestStatus.CONCLUDED
            and pending is None
            and run is not None
            and launch.may_manage(test, actor)
        ),
        ship_needs_analyst=run is not None and not _may_ship(test, run, actor),
        duration_days=launch.duration_of(version) if version is not None else None,
        extension_pending=pending is not None and TestStatus(test.status) is TestStatus.CONCLUDED,
    )


async def decide(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    kind: DecisionKind,
    reason: str,
    duration_days: int | None = None,
    now: datetime,
) -> TestDecision:
    test = await launch.lock_managed(
        session, company_id=company_id, actor_id=actor_id, test_id=test_id
    )
    if TestStatus(test.status) is not TestStatus.CONCLUDED:
        raise ConflictError("decision_not_due")
    text = reason.strip()
    if not text:
        raise ConflictError("decision_reason_required")
    run = await extra.latest_analysis(session, company_id=company_id, test_id=test_id)
    if run is None or run.id != run_id:
        # Решают по выводу на экране: пришёл новый анализ — перечитать.
        raise ConflictError("conclusion_stale")
    actor = await org.get_user(session, company_id=company_id, user_id=actor_id)
    if kind is DecisionKind.SHIP and (actor is None or not _may_ship(test, run, actor)):
        raise ForbiddenError("decision_early_ship")

    if kind is DecisionKind.EXTEND:
        if duration_days is None:
            raise ConflictError("decision_extend_days_required")
        change = await launch.request_extension(
            session,
            test=test,
            actor_id=actor_id,
            duration_days=duration_days,
            reason=text,
            now=now,
        )
        decision = await decisions.record(
            session,
            test=test,
            kind=kind,
            reason=text,
            actor_id=actor_id,
            analysis_run_id=run.id,
            plan_change_id=change.id,
        )
    else:
        decision = await decisions.record(
            session, test=test, kind=kind, reason=text, actor_id=actor_id, analysis_run_id=run.id
        )
        await transitions.move(
            session,
            test=test,
            target=TestStatus.DECIDED,
            actor_id=actor_id,
            details={"decision": kind.value, "analysis_run_id": str(run.id)},
        )
    await letters.test_decided(
        session, test=test, decision=decision, reviewer_id=await _conclusion_reviewer(session, test)
    )
    return decision


def _may_ship(test: Test, run: AnalysisRun, actor: User) -> bool:
    if test.stop_reason is None:
        return True
    # Вывод «выкатывать» одобрен с подтверждением аналитика — это его решение.
    return conclusion.early_ship(run) or can(actor.role, Permission.REVIEW_TESTS)


async def _conclusion_reviewer(session: AsyncSession, test: Test) -> uuid.UUID | None:
    for approval in await conclusion.history(session, test=test):
        if approval.decision == ApprovalDecision.APPROVED:
            return approval.reviewer_id
    return None


async def _plan(session: AsyncSession, *, test: Test) -> TestPlanVersion | None:
    if test.approved_version_id is None:
        return None
    return await service.plan_in_force(session, test=test)
