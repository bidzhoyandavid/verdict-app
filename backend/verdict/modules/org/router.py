"""API компании, участников и команд: /api/v1/company, /members, /teams (S2, S2b).

Каждый эндпоинт работает только в компании вошедшего: `company_id` берётся из
сессии и никогда из запроса. Права — зависимостью `requires(...)` из матрицы
раздела 16.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.auth import service as auth
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.notify import service as notify
from verdict.modules.org import service
from verdict.modules.org.deps import requires
from verdict.modules.org.models import Company, Locale, Role, User, UserStatus
from verdict.modules.org.permissions import Permission
from verdict.modules.org.schemas import (
    CompanyContext,
    CompanyOut,
    CompanyTimezoneIn,
    InviteIn,
    MemberOut,
    MembersOut,
    MemberState,
    MemberUpdateIn,
    TeamDetailOut,
    TeamIn,
    TeamMemberOut,
    TeamMembersIn,
    TeamOut,
    TeamsOut,
    TeamUpdateIn,
)

router = APIRouter(tags=["org"])

ViewCompany = Annotated[Principal, Depends(requires(Permission.VIEW_COMPANY_SETTINGS))]
ManageMembers = Annotated[Principal, Depends(requires(Permission.MANAGE_MEMBERS))]
ManageTeams = Annotated[Principal, Depends(requires(Permission.MANAGE_TEAMS))]
EditContext = Annotated[Principal, Depends(requires(Permission.EDIT_COMPANY_CONTEXT))]


def _company_out(company: Company) -> CompanyOut:
    return CompanyOut(
        id=company.id,
        name=company.name,
        status=company.status,
        timezone=company.timezone,
        context=CompanyContext.model_validate(company.context or {}),
    )


def _state(user: User, invite_expires_at: datetime | None, invited: bool) -> MemberState:
    if user.status == UserStatus.DISABLED:
        return MemberState.DISABLED
    if user.status == UserStatus.INVITED:
        expired = invite_expires_at is not None and invite_expires_at <= datetime.now(UTC)
        if not invited or expired:
            return MemberState.INVITE_EXPIRED
        return MemberState.INVITED
    return MemberState.ACTIVE


async def _queue_invite_emails(
    db: AsyncSession, *, users: list[User], company: Company, actor: User
) -> None:
    """Приглашение каждому: запись ссылки, письмо, commit, затем очередь (notify)."""
    notifications = []
    for user in users:
        token = await auth.create_invite(db, user, created_by=actor.id)
        notifications.append(
            await notify.queue_invite(
                db, user=user, company=company, email_token_id=token.id, inviter=actor
            )
        )
    await db.commit()
    for notification in notifications:
        await notify.deliver_later(notification)


# --- компания и её контекст ---------------------------------------------------------


@router.get("/company")
async def get_company(principal: ViewCompany) -> CompanyOut:
    return _company_out(principal.company)


@router.put("/company/context")
async def update_company_context(
    body: CompanyContext, principal: EditContext, db: DbSession
) -> CompanyOut:
    company = await service.update_company_context(
        db,
        company_id=principal.company.id,
        context=body.model_dump(),
        actor_id=principal.user.id,
    )
    await db.commit()
    return _company_out(company)


@router.put("/company/timezone")
async def update_company_timezone(
    body: CompanyTimezoneIn, principal: EditContext, db: DbSession
) -> CompanyOut:
    company = await service.update_company_timezone(
        db,
        company_id=principal.company.id,
        timezone=body.timezone,
        actor_id=principal.user.id,
    )
    await db.commit()
    return _company_out(company)


# --- участники -------------------------------------------------------------------------


@router.get("/members")
async def list_members(principal: ViewCompany, db: DbSession) -> MembersOut:
    company_id = principal.company.id
    invites = await auth.open_invites(db, company_id)
    return MembersOut(
        members=[
            MemberOut(
                id=view.user.id,
                email=view.user.email,
                name=view.user.name,
                role=Role(view.user.role),
                locale=Locale(view.user.locale),
                state=_state(view.user, invites.get(view.user.id), view.user.id in invites),
                team_ids=view.team_ids,
                approver_team_ids=view.approver_team_ids,
                invite_expires_at=invites.get(view.user.id),
            )
            for view in await service.list_members(db, company_id)
        ]
    )


@router.post("/members/invite", status_code=status.HTTP_201_CREATED)
async def invite_members(body: InviteIn, principal: ManageMembers, db: DbSession) -> MembersOut:
    """Приглашает людей в компанию (S2b-2). Письма отправляет воркер."""
    created = await service.invite_members(
        db,
        company_id=principal.company.id,
        emails=body.emails,
        role=body.role,
        team_ids=body.team_ids,
        locale=body.locale,
        actor_id=principal.user.id,
    )
    await _queue_invite_emails(db, users=created, company=principal.company, actor=principal.user)
    return MembersOut(
        members=[
            MemberOut(
                id=user.id,
                email=user.email,
                name=user.name,
                role=Role(user.role),
                locale=Locale(user.locale),
                state=MemberState.INVITED,
                team_ids=body.team_ids,
                approver_team_ids=[],
            )
            for user in created
        ]
    )


@router.patch("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_member(
    user_id: uuid.UUID, body: MemberUpdateIn, principal: ManageMembers, db: DbSession
) -> None:
    await service.update_member(
        db,
        company_id=principal.company.id,
        user_id=user_id,
        role=body.role,
        team_ids=body.team_ids,
        actor_id=principal.user.id,
    )
    await db.commit()


@router.post("/members/{user_id}/disable", status_code=status.HTTP_204_NO_CONTENT)
async def disable_member(user_id: uuid.UUID, principal: ManageMembers, db: DbSession) -> None:
    """Мягкое удаление: тесты и история остаются за человеком (S2)."""
    await service.set_member_status(
        db,
        company_id=principal.company.id,
        user_id=user_id,
        disabled=True,
        actor_id=principal.user.id,
    )
    # Доступ закрывается сразу: открытые сессии и ссылки из писем больше не работают.
    await auth.close_access(db, user_id)
    await db.commit()


@router.post("/members/{user_id}/enable", status_code=status.HTTP_204_NO_CONTENT)
async def enable_member(user_id: uuid.UUID, principal: ManageMembers, db: DbSession) -> None:
    await service.set_member_status(
        db,
        company_id=principal.company.id,
        user_id=user_id,
        disabled=False,
        actor_id=principal.user.id,
    )
    await db.commit()


@router.post("/members/{user_id}/invite/resend", status_code=status.HTTP_202_ACCEPTED)
async def resend_invite(user_id: uuid.UUID, principal: ManageMembers, db: DbSession) -> None:
    """Новое приглашение вместо прежнего: старая ссылка перестаёт работать (S2)."""
    user = await service.require_member(db, company_id=principal.company.id, user_id=user_id)
    await _queue_invite_emails(db, users=[user], company=principal.company, actor=principal.user)


@router.post("/members/{user_id}/invite/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invite(user_id: uuid.UUID, principal: ManageMembers, db: DbSession) -> None:
    user = await service.require_member(db, company_id=principal.company.id, user_id=user_id)
    await service.mark_invite_revoked(
        db, company_id=principal.company.id, user=user, actor_id=principal.user.id
    )
    await auth.revoke_invites(db, user.id)
    await db.commit()


# --- команды ----------------------------------------------------------------------------


def _team_out(view: service.TeamView) -> TeamOut:
    return TeamOut(
        id=view.team.id,
        name=view.team.name,
        key=view.team.key,
        description=view.team.description,
        member_count=view.member_count,
        approver_ids=view.approver_ids,
    )


@router.get("/teams")
async def list_teams(principal: ViewCompany, db: DbSession) -> TeamsOut:
    views = await service.list_teams(db, principal.company.id)
    return TeamsOut(teams=[_team_out(view) for view in views])


@router.get("/teams/{team_id}")
async def get_team(team_id: uuid.UUID, principal: ViewCompany, db: DbSession) -> TeamDetailOut:
    company_id = principal.company.id
    team = await service.require_team(db, company_id=company_id, team_id=team_id)
    members, approver_ids = await service.team_members(db, company_id=company_id, team_id=team.id)
    invites = await auth.open_invites(db, company_id)
    return TeamDetailOut(
        id=team.id,
        name=team.name,
        key=team.key,
        description=team.description,
        member_count=len(members),
        approver_ids=sorted(approver_ids, key=str),
        members=[
            TeamMemberOut(
                id=user.id,
                name=user.name,
                email=user.email,
                role=Role(user.role),
                state=_state(user, invites.get(user.id), user.id in invites),
                approves=user.id in approver_ids,
            )
            for user in members
        ],
    )


@router.post("/teams", status_code=status.HTTP_201_CREATED)
async def create_team(body: TeamIn, principal: ManageTeams, db: DbSession) -> TeamOut:
    team = await service.create_team(
        db,
        company_id=principal.company.id,
        name=body.name,
        key=body.key,
        description=body.description,
        approver_ids=body.approver_ids,
        actor_id=principal.user.id,
    )
    await db.commit()
    return TeamOut(
        id=team.id,
        name=team.name,
        key=team.key,
        description=team.description,
        member_count=0,
        approver_ids=list(body.approver_ids),
    )


@router.patch("/teams/{team_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_team(
    team_id: uuid.UUID, body: TeamUpdateIn, principal: ManageTeams, db: DbSession
) -> None:
    await service.update_team(
        db,
        company_id=principal.company.id,
        team_id=team_id,
        name=body.name,
        key=body.key,
        description=body.description,
        approver_ids=body.approver_ids,
        actor_id=principal.user.id,
    )
    await db.commit()


@router.put("/teams/{team_id}/members", status_code=status.HTTP_204_NO_CONTENT)
async def set_team_members(
    team_id: uuid.UUID, body: TeamMembersIn, principal: ManageTeams, db: DbSession
) -> None:
    """Состав команды целиком: фронт присылает список, а не разницу."""
    await service.set_team_members(
        db,
        company_id=principal.company.id,
        team_id=team_id,
        user_ids=body.user_ids,
        actor_id=principal.user.id,
    )
    await db.commit()
