"""tech-spec 14.3: в логах нет секретов из строки запроса."""

from __future__ import annotations

import logging

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.stage_0


async def test_request_log_omits_query_string(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        await client.get("/health?token=invite-secret-123")

    request_logs = [r for r in caplog.records if "http_request" in str(r.msg)]
    assert request_logs, "запрос не залогирован"
    assert all("invite-secret-123" not in str(r.msg) for r in caplog.records)
    assert "'path': '/health'" in str(request_logs[-1].msg)
