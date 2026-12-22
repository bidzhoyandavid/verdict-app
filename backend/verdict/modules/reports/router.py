"""API отчёта: /api/v1/tests/{id}/report (S12, S12b; этап 8).

Смотреть отчёт может каждый, кто видит тест (раздел 16, «Смотреть тесты»):
продакт — для команды, аналитик — подробно. Режим выбирает экран, данные одни.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from verdict.modules.auth.deps import DbSession
from verdict.modules.reports import service
from verdict.modules.reports.schemas import ReportOut
from verdict.modules.tests.deps import ViewTests, visible_test

router = APIRouter(
    prefix="/tests/{test_id}", tags=["reports"], dependencies=[Depends(visible_test)]
)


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
    return await service.build(session, run=run, locale=principal.user.locale)
