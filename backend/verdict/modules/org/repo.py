from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.org.models import Company, Team, TeamMember, User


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
