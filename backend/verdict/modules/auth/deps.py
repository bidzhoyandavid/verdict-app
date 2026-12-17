"""Зависимости FastAPI для входа: кто делает запрос, cookie, CSRF.

Любой эндпоинт с `CurrentUser` защищён и сессией, и CSRF для изменяющих
методов — отдельно про CSRF помнить не нужно.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.db import get_session
from verdict.core.errors import ForbiddenError, UnauthorizedError
from verdict.modules.auth import service
from verdict.modules.auth.security import csrf_matches, csrf_token
from verdict.modules.auth.service import Principal, SignedIn

SESSION_COOKIE = "verdict_session"
CSRF_COOKIE = "verdict_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

DbSession = Annotated[AsyncSession, Depends(get_session)]


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


AppSettings = Annotated[Settings, Depends(get_settings_dep)]


def set_session_cookies(
    response: Response, token: str, settings: Settings, max_age: int | None = None
) -> None:
    max_age = max_age if max_age is not None else settings.session_ttl_hours * 3600
    secure = settings.cookie_secure
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )
    # CSRF-cookie читает фронт и кладёт в заголовок — поэтому без HttpOnly.
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token(settings.secret_key.get_secret_value(), token),
        max_age=max_age,
        path="/",
        secure=secure,
        httponly=False,
        samesite="lax",
    )


def sign_in(response: Response, signed: SignedIn, settings: Settings) -> None:
    set_session_cookies(response, signed.token, settings)


def clear_session_cookies(response: Response, settings: Settings) -> None:
    for name in (SESSION_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")


async def current_principal(
    request: Request, response: Response, db: DbSession, settings: AppSettings
) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise UnauthorizedError()
    secret = settings.secret_key.get_secret_value()
    if request.method not in SAFE_METHODS and not csrf_matches(
        secret, token, request.headers.get(CSRF_HEADER, "")
    ):
        raise ForbiddenError("csrf_failed")

    principal, renewed = await service.authenticate(db, token, settings)
    request.state.locale = principal.user.locale
    if renewed:
        # Сессия в базе продлена — продлеваем и cookie, иначе браузер выбросит её раньше.
        set_session_cookies(response, token, settings)
    return principal


CurrentUser = Annotated[Principal, Depends(current_principal)]
