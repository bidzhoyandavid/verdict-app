"""Цепочка api → очередь → worker на настоящей базе."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from verdict.modules.system.tasks import ping

pytestmark = pytest.mark.stage_0


async def test_job_is_deferred_and_executed(app: Any, engine: AsyncEngine) -> None:
    job_id = await ping.defer_async()

    async with engine.connect() as conn:
        status = await conn.scalar(
            text("SELECT status FROM procrastinate_jobs WHERE id = :id"), {"id": job_id}
        )
    assert status == "todo"

    # wait=False: воркер выполняет то, что уже в очереди, и останавливается.
    await app.state.queue.run_worker_async(
        queues=["system"], wait=False, install_signal_handlers=False
    )

    async with engine.connect() as conn:
        status = await conn.scalar(
            text("SELECT status FROM procrastinate_jobs WHERE id = :id"), {"id": job_id}
        )
    assert status == "succeeded"
