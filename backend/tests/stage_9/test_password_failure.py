"""Сбой argon2 — не «неверный пароль» (найдено на этапе 9).

Под нехваткой памяти argon2 бросает `VerificationError`, а не несовпадение.
Раньше вход ловил его как неверный пароль: человек с верным паролем видел
«неверная почта или пароль», и неудачная попытка шла в счёт блокировки (S1).
Теперь это ошибка сервера: попытка не засчитывается.
"""

from __future__ import annotations

import pytest
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import PASSWORD, MakeUser
from verdict.modules.auth import security
from verdict.modules.auth.models import LoginAttempt

pytestmark = pytest.mark.stage_9


async def _attempts(db: AsyncSession, email: str) -> int:
    stmt = select(func.count()).select_from(LoginAttempt).where(LoginAttempt.email == email)
    return int(await db.scalar(stmt) or 0)


async def test_an_argon2_failure_is_a_server_error_not_a_wrong_password(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await make_user()

    def broken(self: PasswordHasher, hash: str, password: str) -> bool:
        raise VerificationError("Memory allocation error")

    monkeypatch.setattr(PasswordHasher, "verify", broken)
    response = await api.post(
        "/api/v1/auth/login", json={"email": user.email, "password": PASSWORD}
    )
    assert response.status_code == 500
    assert await _attempts(db, user.email) == 0


async def test_a_wrong_password_is_still_a_wrong_password() -> None:
    stored = await security.hash_password(PASSWORD)
    assert (await security.verify_password(stored, PASSWORD)).ok is True
    assert (await security.verify_password(stored, "not the password 1")).ok is False
    assert (await security.verify_password("not-a-hash", PASSWORD)).ok is False
    assert (await security.verify_password(None, PASSWORD)).ok is False
