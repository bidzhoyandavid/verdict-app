"""17.2: AuditLog пишется на тестовое изменение, в той же транзакции."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany
from verdict.core.ids import new_id
from verdict.modules.audit import service as audit

pytestmark = pytest.mark.stage_0


async def test_record_is_written_with_change(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()
    company, actor, obj = created.company.id, created.owner.id, new_id()

    audit.record(
        db,
        company_id=company,
        actor_id=actor,
        action="test.renamed",
        object_type="test",
        object_id=obj,
        details={"from": "A", "to": "B"},
    )
    await db.commit()

    entries = await audit.history(db, company_id=company, object_type="test", object_id=obj)
    assert len(entries) == 1
    assert entries[0].actor_id == actor
    assert entries[0].details == {"from": "A", "to": "B"}
    assert entries[0].created_at is not None


async def test_rollback_drops_record(db: AsyncSession, make_company: MakeCompany) -> None:
    company, obj = (await make_company()).company.id, new_id()

    audit.record(db, company_id=company, action="test.created", object_type="test", object_id=obj)
    await db.flush()
    await db.rollback()

    assert await audit.history(db, company_id=company, object_type="test", object_id=obj) == []


async def test_history_isolated_by_company(db: AsyncSession, make_company: MakeCompany) -> None:
    company_a, company_b = (await make_company()).company.id, (await make_company()).company.id
    obj = new_id()
    audit.record(db, company_id=company_a, action="x", object_type="test", object_id=obj)
    await db.commit()

    assert await audit.history(db, company_id=company_b, object_type="test", object_id=obj) == []


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'forged' WHERE id = :id",
        "DELETE FROM audit_log WHERE id = :id",
    ],
)
async def test_audit_log_is_append_only(db: AsyncSession, statement: str) -> None:
    entry = audit.record(db, action="x", object_type="test", object_id=new_id())
    await db.commit()

    with pytest.raises(DBAPIError, match="append-only"):
        await db.execute(text(statement), {"id": entry.id})
