"""Единый формат ошибок {code, message, details} (tech-spec 8)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from verdict.core.errors import ConflictError, install_error_handlers

pytestmark = pytest.mark.stage_0


class Payload(BaseModel):
    password: str
    count: int


def build_app() -> FastAPI:
    app = FastAPI()
    router = APIRouter()

    @router.post("/echo")
    async def echo(payload: Payload) -> dict[str, int]:
        return {"count": payload.count}

    @router.get("/conflict")
    async def conflict() -> None:
        raise ConflictError(details={"field": "name"})

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("SELECT * FROM users WHERE email='a@b.c'")

    app.include_router(router)
    install_error_handlers(app)
    return app


@pytest.fixture
async def http() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=build_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_not_found_format(http: AsyncClient) -> None:
    response = await http.get("/nope", headers={"accept-language": "ru"})

    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "message": "Не найдено.", "details": {}}


async def test_message_follows_accept_language(http: AsyncClient) -> None:
    response = await http.get("/nope", headers={"accept-language": "en-US,en;q=0.9"})

    assert response.json()["message"] == "Not found."


async def test_unknown_language_falls_back_to_default(http: AsyncClient) -> None:
    response = await http.get("/nope", headers={"accept-language": "de"})

    assert response.json()["message"] == "Не найдено."


async def test_app_error_keeps_code_and_details(http: AsyncClient) -> None:
    response = await http.get("/conflict")

    assert response.status_code == 409
    assert response.json()["code"] == "conflict"
    assert response.json()["details"] == {"field": "name"}


async def test_validation_error_hides_submitted_values(http: AsyncClient) -> None:
    response = await http.post("/echo", json={"password": "hunter2", "count": "many"})

    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "validation_error"
    assert body["details"]["fields"] == [{"loc": ["body", "count"], "type": "int_parsing"}]
    assert "hunter2" not in response.text
    assert "many" not in response.text


async def test_unhandled_error_hides_internals(http: AsyncClient) -> None:
    response = await http.get("/boom")

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "SELECT" not in response.text
    assert "a@b.c" not in response.text
