from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.auth.models import (
    AuthSession,
    Credential,
    EmailToken,
    LoginAttempt,
    TokenPurpose,
)


async def password_hash(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    return await session.scalar(
        select(Credential.password_hash).where(Credential.user_id == user_id)
    )


async def set_password_hash(session: AsyncSession, user_id: uuid.UUID, value: str) -> None:
    stmt = insert(Credential).values(user_id=user_id, password_hash=value)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Credential.user_id],
        set_={"password_hash": value, "updated_at": func.now()},
    )
    await session.execute(stmt)


# --- сессии ---------------------------------------------------------------------------


async def session_by_hash(session: AsyncSession, token_hash: bytes) -> AuthSession | None:
    return await session.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash))


async def delete_session(session: AsyncSession, session_id: uuid.UUID) -> None:
    await session.execute(delete(AuthSession).where(AuthSession.id == session_id))


async def delete_user_sessions(
    session: AsyncSession, user_id: uuid.UUID, *, keep: uuid.UUID | None = None
) -> None:
    stmt = delete(AuthSession).where(AuthSession.user_id == user_id)
    if keep is not None:
        stmt = stmt.where(AuthSession.id != keep)
    await session.execute(stmt)


# --- попытки входа --------------------------------------------------------------------


async def recent_failures(session: AsyncSession, email: str, window: timedelta) -> int:
    stmt = select(func.count()).where(
        LoginAttempt.email == email,
        LoginAttempt.succeeded.is_(False),
        LoginAttempt.created_at > func.now() - window,
    )
    return int(await session.scalar(stmt) or 0)


async def clear_failures(session: AsyncSession, email: str) -> None:
    await session.execute(delete(LoginAttempt).where(LoginAttempt.email == email))


async def delete_old_attempts(session: AsyncSession, older_than: timedelta) -> int:
    result = await session.execute(
        delete(LoginAttempt)
        .where(LoginAttempt.created_at < func.now() - older_than)
        .returning(LoginAttempt.id)
    )
    return len(result.all())


async def delete_expired_sessions(session: AsyncSession) -> int:
    result = await session.execute(
        delete(AuthSession).where(AuthSession.expires_at < func.now()).returning(AuthSession.id)
    )
    return len(result.all())


# --- ссылки из писем ------------------------------------------------------------------


async def get_email_token(session: AsyncSession, token_id: uuid.UUID) -> EmailToken | None:
    return await session.get(EmailToken, token_id)


async def email_token_by_hash(session: AsyncSession, token_hash: bytes) -> EmailToken | None:
    return await session.scalar(select(EmailToken).where(EmailToken.token_hash == token_hash))


async def revoke_open_tokens(session: AsyncSession, *, user_id: uuid.UUID, purpose: str) -> None:
    """Отзывает неиспользованные ссылки: действует только самая свежая."""
    await session.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user_id,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
            EmailToken.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )


async def token_requested_since(
    session: AsyncSession, *, user_id: uuid.UUID, purpose: str, window: timedelta
) -> bool:
    stmt = select(EmailToken.id).where(
        EmailToken.user_id == user_id,
        EmailToken.purpose == purpose,
        EmailToken.created_at > func.now() - window,
    )
    return (await session.scalar(stmt.limit(1))) is not None


async def open_invites(
    session: AsyncSession, company_id: uuid.UUID
) -> dict[uuid.UUID, datetime | None]:
    """Действующие приглашения компании: пользователь → срок ссылки (None — ещё не выписана)."""
    stmt = select(EmailToken.user_id, EmailToken.expires_at).where(
        EmailToken.company_id == company_id,
        EmailToken.purpose == TokenPurpose.INVITE,
        EmailToken.used_at.is_(None),
        EmailToken.revoked_at.is_(None),
    )
    return {row[0]: row[1] for row in (await session.execute(stmt)).all()}
