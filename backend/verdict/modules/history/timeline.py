"""Полная история теста (H1, S17): версии плана, одобрения и возвраты, прогоны
анализа с запросами и итогом, решения — одной лентой по времени.

Ничего нового не хранит: собирает то, что уже записали модули тестов и анализа,
через их сервисы.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.analysis import service as analysis
from verdict.modules.analysis.models import AnalysisPurpose
from verdict.modules.history.schemas import TimelineEventOut, TimelineQueryOut
from verdict.modules.tests import decisions, review
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import DecisionKind, Test


async def timeline(session: AsyncSession, *, test: Test) -> list[TimelineEventOut]:
    company_id = test.company_id
    versions = await tests.list_plan_versions(session, company_id=company_id, test_id=test.id)
    number = {version.id: version.number for version in versions}
    events = [
        TimelineEventOut(
            id=version.id,
            kind="plan_version",
            at=version.created_at,
            actor_id=version.created_by,
            plan_version=version.number,
        )
        for version in versions
    ]
    events += [
        TimelineEventOut(
            id=approval.id,
            kind="approval",
            at=approval.created_at,
            actor_id=approval.reviewer_id,
            plan_version=number.get(approval.plan_version_id),
            approval_kind=approval.kind,
            approval_decision=approval.decision,
            comment=approval.comment,
            run_id=approval.analysis_run_id,
        )
        for approval in await review.list_approvals(session, company_id=company_id, test_id=test.id)
    ]
    for purpose in AnalysisPurpose:
        for run in await analysis.list_runs(
            session, company_id=company_id, test_id=test.id, purpose=purpose
        ):
            queries = await analysis.query_runs(session, run=run)
            verdict = (run.results or {}).get("verdict") or {}
            events.append(
                TimelineEventOut(
                    id=run.id,
                    kind="analysis",
                    at=run.created_at,
                    actor_id=run.created_by,
                    plan_version=number.get(run.plan_version_id),
                    run_id=run.id,
                    purpose=run.purpose,
                    status=run.status,
                    verdict=verdict.get("code"),
                    request=run.request,
                    queries=[
                        TimelineQueryOut(
                            id=query.id,
                            status=query.status,
                            sql=query.sql_template or query.sql,
                        )
                        for query in queries
                    ],
                )
            )
    events += [
        TimelineEventOut(
            id=decision.id,
            kind="decision",
            at=decision.created_at,
            actor_id=decision.decided_by,
            run_id=decision.analysis_run_id,
            decision=DecisionKind(decision.kind),
            reason=decision.reason,
        )
        for decision in await decisions.list_decisions(
            session, company_id=company_id, test_id=test.id
        )
    ]
    # `now()` — время начала транзакции: события одной транзакции равны по
    # времени, порядок держит id (UUIDv7 растёт со временем).
    return sorted(events, key=lambda event: (event.at, event.id))
