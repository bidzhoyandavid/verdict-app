"""API истории тестов (S16-h): поиск и фильтры, сводка по метрике."""

from __future__ import annotations

import uuid
from datetime import date
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from verdict.modules.auth.deps import DbSession
from verdict.modules.history import service, timeline
from verdict.modules.history.schemas import HistoryOut, TimelineEventOut
from verdict.modules.tests.deps import ViewTests, VisibleTest, visible_team_ids
from verdict.modules.tests.models import DecisionKind

router = APIRouter(tags=["history"])


@router.get("/history", response_model=HistoryOut)
async def history(
    session: DbSession,
    principal: ViewTests,
    q: str | None = None,
    metric_id: uuid.UUID | None = None,
    team_id: uuid.UUID | None = None,
    decision: DecisionKind | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> HistoryOut:
    """Завершённые тесты видимых команд: владелец — всех, остальные — своих."""
    return await service.history(
        session,
        company_id=principal.user.company_id,
        team_ids=await visible_team_ids(session, principal),
        zone=ZoneInfo(principal.company.timezone),
        filters=service.Filters(
            search=q,
            metric_id=metric_id,
            team_id=team_id,
            decision=decision,
            date_from=date_from,
            date_to=date_to,
        ),
    )


@router.get("/tests/{test_id}/timeline", response_model=list[TimelineEventOut])
async def test_timeline(test: VisibleTest, session: DbSession) -> list[TimelineEventOut]:
    """Полная история теста (H1, S17) — всем, кто видит тест."""
    return await timeline.timeline(session, test=test)
