"""API отчёта: /api/v1/tests/{id}/report (S12, S12b; этап 8).

Смотреть отчёт может каждый, кто видит тест (раздел 16, «Смотреть тесты»):
продакт — для команды, аналитик — подробно. Режим выбирает экран, данные одни.
Одобрить или вернуть вывод — право «одобрять, возвращать дизайн и вывод»;
«тот же аналитик, не автор» проверяет `analysis/conclusion.py`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from verdict.modules.analysis import conclusion
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.notify import service as notify
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission
from verdict.modules.reports import service
from verdict.modules.reports.schemas import ConclusionIn, ConclusionReturnIn, ReportOut
from verdict.modules.tests.deps import ViewTests, visible_test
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
