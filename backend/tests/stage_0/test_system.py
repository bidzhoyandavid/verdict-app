from __future__ import annotations

import pytest
from httpx import AsyncClient

from verdict.modules.system import service

pytestmark = pytest.mark.stage_0


async def test_health_ok(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_request_id_returned_and_preserved(client: AsyncClient) -> None:
    generated = await client.get("/health")
    passed = await client.get("/health", headers={"x-request-id": "req-123"})

    assert generated.headers["x-request-id"]
    assert passed.headers["x-request-id"] == "req-123"


async def test_ready_when_all_checks_pass(client: AsyncClient) -> None:
    response = await client.get("/ready")

    body = response.json()
    assert response.status_code == 200, body
    assert body["status"] == "ready"
    assert set(body["checks"]) == {"database", "migrations", "queue"}
    assert all(check["ok"] for check in body["checks"].values())
    assert body["version"]


async def test_ready_503_when_migrations_behind(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Код ждёт миграцию, которой нет в базе, — как после обновления образа без миграций.
    monkeypatch.setattr(service, "alembic_heads", lambda: frozenset({"9999"}))

    response = await client.get("/ready")

    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "not_ready"
    assert body["checks"]["migrations"] == {"ok": False, "reason": "migrations_behind"}
    assert body["checks"]["database"]["ok"] is True


async def test_starts_without_external_verdict_services(client: AsyncClient) -> None:
    """17.2: продукт стартует без Sentry, модели, почты и S3 — только с базой."""
    from verdict.config import get_settings

    settings = get_settings()
    assert settings.sentry_dsn.get_secret_value() == ""
    assert settings.llm_provider == "fake"
    assert settings.files_backend == "local"

    response = await client.get("/ready")
    assert response.status_code == 200


async def test_openapi_under_api_prefix(client: AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")

    assert response.status_code == 200
    assert "/health" in response.json()["paths"]
