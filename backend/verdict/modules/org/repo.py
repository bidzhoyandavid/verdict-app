from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.org.models import (
    Company,
    Role,
    Team,
    TeamApprover,
    TeamMember,
    User,
    UserStatus,
)


async def company_name_taken(session: AsyncSession, name: str) -> bool:
    stmt = select(Company.id).where(func.lower(Company.name) == name.lower())
    return (await session.scalar(stmt)) is not None


async def get_company(session: AsyncSession, company_id: uuid.UUID) -> Company | None:
    return await session.get(Company, company_id)


async def company_by_name(session: AsyncSession, name: str) -> Company | None:
    return await session.scalar(select(Company).where(func.lower(Company.name) == name.lower()))


async def user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email))


async def get_user(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> User | None:
    # company_id в фильтре всегда: чужой id не находится, даже если угадан.
    stmt = select(User).where(User.id == user_id, User.company_id == company_id)
    return await session.scalar(stmt)


async def user_with_company(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[User, Company] | None:
    stmt = (
        select(User, Company)
        .join(Company, Company.id == User.company_id)
        .where(User.id == user_id, User.company_id == company_id)
    )
    row = (await session.execute(stmt)).first()
    return (row[0], row[1]) if row else None


async def team_names_of(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> list[str]:
    stmt = (
        select(Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.user_id == user_id, TeamMember.company_id == company_id)
        .order_by(func.lower(Team.name))
    )
    return list(await session.scalars(stmt))


async def team_ids_of(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> list[uuid.UUID]:
    stmt = select(TeamMember.team_id).where(
        TeamMember.user_id == user_id, TeamMember.company_id == company_id
    )
    return list(await session.scalars(stmt))


# --- участники ------------------------------------------------------------------------


async def list_users(session: AsyncSession, company_id: uuid.UUID) -> list[User]:
    stmt = (
        select(User)
        .where(User.company_id == company_id)
        .order_by(User.status != UserStatus.ACTIVE, func.lower(User.name), User.email)
    )
    return list(await session.scalars(stmt))


async def active_owners(
    session: AsyncSession, company_id: uuid.UUID, *, exclude: uuid.UUID | None = None
) -> int:
    stmt = select(func.count()).where(
        User.company_id == company_id,
        User.role == Role.OWNER,
        User.status == UserStatus.ACTIVE,
    )
    if exclude is not None:
        stmt = stmt.where(User.id != exclude)
    return int(await session.scalar(stmt) or 0)


async def active_user_ids(
    session: AsyncSession, company_id: uuid.UUID, roles: Collection[Role]
) -> list[uuid.UUID]:
    stmt = (
        select(User.id)
        .where(
            User.company_id == company_id,
            User.role.in_(list(roles)),
            User.status == UserStatus.ACTIVE,
        )
        .order_by(User.created_at)
    )
    return list(await session.scalars(stmt))


async def active_owner_ids(session: AsyncSession, company_id: uuid.UUID) -> list[uuid.UUID]:
    stmt = (
        select(User.id)
        .where(
            User.company_id == company_id,
            User.role == Role.OWNER,
            User.status == UserStatus.ACTIVE,
        )
        .order_by(User.created_at)
    )
    return list(await session.scalars(stmt))


async def users_by_ids(
    session: AsyncSession, company_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> list[User]:
    if not ids:
        return []
    stmt = select(User).where(User.company_id == company_id, User.id.in_(ids))
    return list(await session.scalars(stmt))


# --- команды --------------------------------------------------------------------------


async def list_teams(session: AsyncSession, company_id: uuid.UUID) -> list[Team]:
    stmt = select(Team).where(Team.company_id == company_id).order_by(func.lower(Team.name))
    return list(await session.scalars(stmt))


async def get_team(
    session: AsyncSession, *, company_id: uuid.UUID, team_id: uuid.UUID
) -> Team | None:
    stmt = select(Team).where(Team.id == team_id, Team.company_id == company_id)
    return await session.scalar(stmt)


async def lock_team(
    session: AsyncSession, *, company_id: uuid.UUID, team_id: uuid.UUID
) -> Team | None:
    stmt = select(Team).where(Team.company_id == company_id, Team.id == team_id)
    return (
        await session.scalars(stmt.with_for_update().execution_options(populate_existing=True))
    ).one_or_none()


async def team_name_taken(
    session: AsyncSession, *, company_id: uuid.UUID, name: str, exclude: uuid.UUID | None = None
) -> bool:
    stmt = select(Team.id).where(
        Team.company_id == company_id, func.lower(Team.name) == name.lower()
    )
    if exclude is not None:
        stmt = stmt.where(Team.id != exclude)
    return (await session.scalar(stmt)) is not None


async def team_links(
    session: AsyncSession, company_id: uuid.UUID, *, approvers: bool
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Пары (team_id, user_id) всей компании: списки собираются без запроса на строку."""
    link = TeamApprover if approvers else TeamMember
    stmt = select(link.team_id, link.user_id).where(link.company_id == company_id)
    return [(row[0], row[1]) for row in (await session.execute(stmt)).all()]


async def set_team_links(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    team_id: uuid.UUID,
    user_ids: Sequence[uuid.UUID],
    approvers: bool,
) -> None:
    """Заменяет состав команды или список одобряющих целиком."""
    link = TeamApprover if approvers else TeamMember
    await session.execute(
        delete(link).where(link.team_id == team_id, link.company_id == company_id)
    )
    for user_id in dict.fromkeys(user_ids):
        session.add(link(team_id=team_id, user_id=user_id, company_id=company_id))
    await session.flush()


async def set_user_teams(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    user_id: uuid.UUID,
    team_ids: Sequence[uuid.UUID],
) -> None:
    """Команды участника целиком. Одобрение в командах, из которых он вышел, снимается."""
    keep = list(dict.fromkeys(team_ids))
    await session.execute(
        delete(TeamMember).where(TeamMember.user_id == user_id, TeamMember.company_id == company_id)
    )
    for team_id in keep:
        session.add(TeamMember(team_id=team_id, user_id=user_id, company_id=company_id))
    stmt = delete(TeamApprover).where(
        TeamApprover.user_id == user_id, TeamApprover.company_id == company_id
    )
    if keep:
        stmt = stmt.where(TeamApprover.team_id.not_in(keep))
    await session.execute(stmt)
    await session.flush()


async def drop_approver(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    await session.execute(
        delete(TeamApprover).where(
            TeamApprover.user_id == user_id, TeamApprover.company_id == company_id
        )
    )


async def teams_of_user(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> list[uuid.UUID]:
    stmt = select(TeamMember.team_id).where(
        TeamMember.user_id == user_id, TeamMember.company_id == company_id
    )
    return list(await session.scalars(stmt))


async def team_member_counts(session: AsyncSession, company_id: uuid.UUID) -> dict[uuid.UUID, int]:
    stmt = (
        select(TeamMember.team_id, func.count())
        .where(TeamMember.company_id == company_id)
        .group_by(TeamMember.team_id)
    )
    return {row[0]: int(row[1]) for row in (await session.execute(stmt)).all()}
