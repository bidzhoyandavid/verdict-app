"""Решения по тесту (S14, V8): запись и чтение. Кто и когда решает — в
`analysis/decision.py`: там знают анализ, по которому решали."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.audit import service as audit
from verdict.modules.tests.models import DecisionKind, Test, TestDecision


async def record(
    session: AsyncSession,
    *,
    test: Test,
    kind: DecisionKind,
    reason: str,
    actor_id: uuid.UUID,
    analysis_run_id: uuid.UUID,
    plan_change_id: uuid.UUID | None = None,
) -> TestDecision:
    decision = TestDecision(
        test_id=test.id,
        company_id=test.company_id,
        kind=kind,
        reason=reason,
        decided_by=actor_id,
        analysis_run_id=analysis_run_id,
        plan_change_id=plan_change_id,
    )
    session.add(decision)
    await session.flush()
    audit.record(
        session,
        company_id=test.company_id,
        actor_id=actor_id,
        action=f"test.decision.{kind.value}",
        object_type="test_decision",
        object_id=decision.id,
        details={"test_id": str(test.id), "analysis_run_id": str(analysis_run_id)},
    )
    return decision


async def list_decisions(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[TestDecision]:
    """Решения теста, сверху последнее."""
    stmt = (
        select(TestDecision)
        .where(TestDecision.company_id == company_id, TestDecision.test_id == test_id)
        .order_by(TestDecision.created_at.desc(), TestDecision.id.desc())
    )
    return list(await session.scalars(stmt))
