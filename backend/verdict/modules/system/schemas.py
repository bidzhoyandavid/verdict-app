from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Check(BaseModel):
    ok: bool
    # Причина без деталей подключения: /ready виден без входа.
    reason: str = ""


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    version: str
    checks: dict[str, Check]
