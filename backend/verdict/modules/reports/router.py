"""API отчёта: /api/v1/tests/{id}/report (S12, S12b; этап 8).

Смотреть отчёт может каждый, кто видит тест (раздел 16, «Смотреть тесты»):
продакт — для команды, аналитик — подробно. Режим выбирает экран, данные одни.
Одобрить или вернуть вывод — право «одобрять, возвращать дизайн и вывод»;
«тот же аналитик, не автор» проверяет `analysis/conclusion.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status

from verdict.modules.analysis import conclusion, decision
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.notify import service as notify
from verdict.modules.org import service as org
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission
from verdict.modules.reports import service
from verdict.modules.reports.schemas import (
    ConclusionIn,
    ConclusionReturnIn,
    DecisionIn,
    DecisionOut,
    DecisionStateOut,
    PersonOut,
    ReportOut,
)
from verdict.modules.tests import decisions
from verdict.modules.tests.deps import ViewTests, VisibleTest, visible_test
from verdict.modules.tests.models import TestDecision
from verdict.modules.tests.schemas import ApprovalOut

router = APIRouter(
    prefix="/tests/{test_id}", tags=["reports"], dependencies=[Depends(visible_test)]
)

ReviewTests = Annotated[Principal, Depends(requires(Permission.REVIEW_TESTS))]


@router.get("/report", response_model=ReportOut)
async def get_report(
    test_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    run_id: uuid.UUID | None = None,
) -> ReportOut:
    """Отчёт по последнему готовому прогону или по названному (`run_id`)."""
    run = await service.find_run(
        session, company_id=principal.user.company_id, test_id=test_id, run_id=run_id
    )
    return await service.build(
        session, run=run, locale=principal.user.locale, actor_id=principal.user.id
    )


@router.post("/conclusion/approve", response_model=ApprovalOut)
async def approve_conclusion(
    test_id: uuid.UUID, payload: ConclusionIn, session: DbSession, principal: ReviewTests
) -> ApprovalOut:
    """«Одобрить вывод» (S12): тест — в «Вывод готов», автору — письмо «пора решать»."""
    approval = await conclusion.approve(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=payload.run_id,
        comment=payload.comment,
        confirm_early_ship=payload.confirm_early_ship,
    )
    await session.commit()
    await notify.deliver_queued(session)
    return ApprovalOut.model_validate(approval, from_attributes=True)


@router.post("/conclusion/return", response_model=ApprovalOut)
async def return_conclusion(
    test_id: uuid.UUID, payload: ConclusionReturnIn, session: DbSession, principal: ReviewTests
) -> ApprovalOut:
    """«Вернуть с вопросом» (S12): автор отвечает повторным анализом (S11a)."""
    approval = await conclusion.send_back(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=payload.run_id,
        comment=payload.comment,
    )
    await session.commit()
    await notify.deliver_queued(session)
    return ApprovalOut.model_validate(approval, from_attributes=True)


@router.get("/decision", response_model=DecisionStateOut)
async def get_decision(
    test: VisibleTest, session: DbSession, principal: ViewTests
) -> DecisionStateOut:
    """S14: можно ли этому человеку решать и прошлые решения."""
    state = await decision.standing(session, test=test, actor=principal.user)
    return DecisionStateOut(
        can_decide=state.can_decide,
        ship_needs_analyst=state.ship_needs_analyst,
        duration_days=state.duration_days,
        extension_pending=state.extension_pending,
        history=[
            await _decision_out(session, principal, item)
            for item in await decisions.list_decisions(
                session, company_id=test.company_id, test_id=test.id
            )
        ],
    )


@router.post("/decision", response_model=DecisionOut, status_code=status.HTTP_201_CREATED)
async def make_decision(
    test_id: uuid.UUID, payload: DecisionIn, session: DbSession, principal: ViewTests
) -> DecisionOut:
    """«Зафиксировать решение» (S14). Кто вправе — автор, аналитик, владелец — решает
    сервис: право «смотреть» здесь только пропуск к тесту."""
    made = await decision.decide(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=payload.run_id,
        kind=payload.kind,
        reason=payload.reason,
        duration_days=payload.duration_days,
        now=datetime.now(UTC),
    )
    await session.commit()
    await notify.deliver_queued(session)
    return await _decision_out(session, principal, made)


async def _decision_out(
    session: DbSession, principal: Principal, item: TestDecision
) -> DecisionOut:
    member = await org.get_user(
        session, company_id=principal.user.company_id, user_id=item.decided_by
    )
    return DecisionOut(
        id=item.id,
        kind=item.kind,
        reason=item.reason,
        decided_by=PersonOut(id=item.decided_by, name=member.name if member else ""),
        analysis_run_id=item.analysis_run_id,
        plan_change_id=item.plan_change_id,
        created_at=item.created_at,
    )
