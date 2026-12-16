"""API входа: /api/v1/auth/… (S1, S1b, меню профиля).

Токены ссылок приходят в теле запроса, а не в пути: путь попадает в журналы
прокси и в заголовок Referer.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from verdict.modules.auth import service
from verdict.modules.auth.deps import (
    AppSettings,
    CurrentUser,
    DbSession,
    clear_session_cookies,
    sign_in,
)
from verdict.modules.auth.schemas import (
    CompanyOut,
    InviteAcceptIn,
    InviteOut,
    InviteTokenIn,
    LoginIn,
    Me,
    PasswordChangeIn,
    PasswordForgotIn,
    PasswordResetIn,
    ProfileIn,
)
from verdict.modules.notify import service as notify
from verdict.modules.org.models import Company, Locale, Role, User
from verdict.modules.org.permissions import permissions_for

router = APIRouter(prefix="/auth", tags=["auth"])


def _me(user: User, company: Company) -> Me:
    return Me(
        id=user.id,
        email=user.email,
        name=user.name,
        role=user.role,
        locale=Locale(user.locale),
        company=CompanyOut(id=company.id, name=company.name),
        permissions=[p.value for p in permissions_for(Role(user.role))],
    )


def _user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")


@router.post("/login")
async def login(
    body: LoginIn, request: Request, response: Response, db: DbSession, settings: AppSettings
) -> Me:
    signed = await service.login(
        db,
        email=body.email,
        password=body.password,
        settings=settings,
        user_agent=_user_agent(request),
    )
    sign_in(response, signed, settings)
    request.state.locale = signed.user.locale
    return _me(signed.user, signed.company)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    principal: CurrentUser, response: Response, db: DbSession, settings: AppSettings
) -> None:
    await service.logout(db, principal)
    clear_session_cookies(response, settings)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    principal: CurrentUser, response: Response, db: DbSession, settings: AppSettings
) -> None:
    await service.logout_everywhere(db, principal)
    clear_session_cookies(response, settings)


@router.get("/me")
async def me(principal: CurrentUser) -> Me:
    return _me(principal.user, principal.company)


@router.patch("/me")
async def update_me(body: ProfileIn, principal: CurrentUser, db: DbSession, request: Request) -> Me:
    await service.update_profile(db, principal, name=body.name, locale=body.locale)
    request.state.locale = principal.user.locale
    return _me(principal.user, principal.company)


@router.post("/password/change", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(body: PasswordChangeIn, principal: CurrentUser, db: DbSession) -> None:
    await service.change_password(
        db, principal, current=body.current_password, new=body.new_password
    )


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(body: PasswordForgotIn, db: DbSession) -> None:
    """Ответ всегда 202: по нему нельзя понять, зарегистрирована ли почта.

    Письмо собирает и отправляет воркер; api только ставит задачу.
    """
    token_id = await service.request_password_reset(db, body.email)
    if token_id is None:
        return
    notification = await notify.queue_password_reset(db, email_token_id=token_id)
    await db.commit()
    await notify.deliver_later(notification)


@router.post("/password/reset")
async def reset_password(
    body: PasswordResetIn,
    request: Request,
    response: Response,
    db: DbSession,
    settings: AppSettings,
) -> Me:
    signed = await service.reset_password(
        db, body.token, password=body.password, settings=settings, user_agent=_user_agent(request)
    )
    sign_in(response, signed, settings)
    request.state.locale = signed.user.locale
    return _me(signed.user, signed.company)


@router.post("/invite/lookup")
async def invite_lookup(body: InviteTokenIn, db: DbSession) -> InviteOut:
    info = await service.invite_info(db, body.token)
    return InviteOut(
        email=info.email,
        name=info.name,
        role=info.role,
        locale=Locale(info.locale),
        company_name=info.company_name,
        inviter_name=info.inviter_name,
        team_names=info.team_names,
        expires_at=info.expires_at,
    )


@router.post("/invite/accept")
async def invite_accept(
    body: InviteAcceptIn,
    request: Request,
    response: Response,
    db: DbSession,
    settings: AppSettings,
) -> Me:
    signed = await service.accept_invite(
        db,
        body.token,
        name=body.name,
        password=body.password,
        locale=body.locale,
        settings=settings,
        user_agent=_user_agent(request),
    )
    sign_in(response, signed, settings)
    request.state.locale = signed.user.locale
    if signed.invited_by is not None:
        # «Анна присоединилась» — пригласившему (S1b).
        notification = await notify.queue_member_joined(
            db, member=signed.user, company=signed.company, inviter_id=signed.invited_by
        )
        await db.commit()
        await notify.deliver_later(notification)
    return _me(signed.user, signed.company)
