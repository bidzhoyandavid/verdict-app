"""Вход, сессии, пароли, приглашения (ТЗ A1–A3, S1, S1b; tech-spec 7).

Функции, которые вызывает api, сами делают commit: неудачная попытка входа должна
сохраниться, даже когда ответ — ошибка.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    GoneError,
    NotFoundError,
    TooManyRequestsError,
    UnauthorizedError,
    register_messages,
)
from verdict.modules.audit import service as audit
from verdict.modules.auth import repo
from verdict.modules.auth.models import AuthSession, EmailToken, LoginAttempt, TokenPurpose
from verdict.modules.auth.security import (
    hash_password,
    new_token,
    password_is_strong,
    token_hash,
    verify_password,
)
from verdict.modules.org import service as org
from verdict.modules.org.models import Company, CompanyStatus, Locale, User, UserStatus

log = structlog.get_logger(__name__)

register_messages(
    {
        "invalid_credentials": {
            "ru": "Неверная почта или пароль.",
            "en": "Incorrect email or password.",
        },
        "login_locked": {
            "ru": "Слишком много неудачных попыток. Попробуйте через 15 минут.",
            "en": "Too many failed attempts. Try again in 15 minutes.",
        },
        "company_disabled": {
            "ru": "Доступ компании приостановлен, свяжитесь с нами.",
            "en": "Your company's access is suspended. Please contact us.",
        },
        "csrf_failed": {
            "ru": "Страница устарела. Обновите её и повторите.",
            "en": "This page is out of date. Reload it and try again.",
        },
        "weak_password": {
            "ru": "Пароль — от 10 символов, буквы и цифры.",
            "en": "Password must be at least 10 characters with letters and digits.",
        },
        "wrong_current_password": {
            "ru": "Текущий пароль неверен.",
            "en": "Current password is incorrect.",
        },
        "name_required": {"ru": "Укажите имя.", "en": "Please enter your name."},
        "link_invalid": {
            "ru": "Ссылка недействительна.",
            "en": "This link is not valid.",
        },
        "link_expired": {
            "ru": "Срок ссылки истёк. Попросите владельца отправить приглашение повторно.",
            "en": "This link has expired. Ask the owner to send the invitation again.",
        },
        "reset_link_expired": {
            "ru": "Срок ссылки истёк. Запросите сброс пароля ещё раз.",
            "en": "This link has expired. Request a password reset again.",
        },
        "link_used": {
            "ru": "Ссылка уже использована. Войдите с паролем.",
            "en": "This link has already been used. Sign in with your password.",
        },
    }
)

LOCK_THRESHOLD = 5
LOCK_WINDOW = timedelta(minutes=15)
# Чаще продлевать сессию незачем: это запись в базу на каждый запрос.
SESSION_TOUCH_EVERY = timedelta(hours=1)
# Письмо сброса не чаще раза в минуту: форма не должна превращаться в спам-пушку.
RESET_REQUEST_INTERVAL = timedelta(minutes=1)
USER_AGENT_MAX = 300


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Principal:
    """Кто делает запрос: пользователь, компания, сессия."""

    user: User
    company: Company
    session: AuthSession


@dataclass(frozen=True)
class SignedIn:
    """Новая сессия: сырой токен уходит в cookie и больше нигде не живёт."""

    token: str
    user: User
    company: Company
    expires_at: datetime
    # Кто пригласил — заполнено только при входе по приглашению: по нему router
    # ставит письмо «Анна присоединилась». Само письмо auth не трогает, иначе
    # auth и notify импортировали бы друг друга.
    invited_by: uuid.UUID | None = None


def _require_strong(password: str) -> None:
    if not password_is_strong(password):
        raise AppError("weak_password")


# --- сессии ---------------------------------------------------------------------------


async def _start_session(
    session: AsyncSession, user: User, company: Company, settings: Settings, user_agent: str
) -> SignedIn:
    token = new_token()
    now = _now()
    expires_at = now + timedelta(hours=settings.session_ttl_hours)
    session.add(
        AuthSession(
            token_hash=token_hash(token),
            user_id=user.id,
            company_id=company.id,
            last_seen_at=now,
            expires_at=expires_at,
            user_agent=user_agent[:USER_AGENT_MAX],
        )
    )
    return SignedIn(token=token, user=user, company=company, expires_at=expires_at)


async def authenticate(
    session: AsyncSession, token: str, settings: Settings
) -> tuple[Principal, bool]:
    """Проверка сессии на каждом запросе. Второе значение — сессия продлена.

    Пользователь и компания проверяются каждый раз, а не при входе: отключение
    пользователя или компании действует сразу, а не когда истечёт сессия.
    """
    auth_session = await repo.session_by_hash(session, token_hash(token))
    now = _now()
    if auth_session is None:
        raise UnauthorizedError()
    if auth_session.expires_at <= now:
        await repo.delete_session(session, auth_session.id)
        await session.commit()
        raise UnauthorizedError()

    found = await org.user_with_company(
        session, company_id=auth_session.company_id, user_id=auth_session.user_id
    )
    if found is None or found[0].status != UserStatus.ACTIVE:
        await repo.delete_user_sessions(session, auth_session.user_id)
        await session.commit()
        raise UnauthorizedError()
    user, company = found
    if company.status != CompanyStatus.ACTIVE:
        raise ForbiddenError("company_disabled")

    renewed = now - auth_session.last_seen_at >= SESSION_TOUCH_EVERY
    if renewed:
        auth_session.last_seen_at = now
        auth_session.expires_at = now + timedelta(hours=settings.session_ttl_hours)
        await session.commit()
    return Principal(user=user, company=company, session=auth_session), renewed


async def login(
    session: AsyncSession, *, email: str, password: str, settings: Settings, user_agent: str = ""
) -> SignedIn:
    """Вход по почте и паролю (S1).

    Ошибка одна на всё — нет почты, нет пароля, неверный пароль, пользователь
    отключён или ещё не принял приглашение: иначе форма входа отвечала бы, кто
    зарегистрирован в Verdict.
    """
    email = email.strip().lower()
    if await repo.recent_failures(session, email, LOCK_WINDOW) >= LOCK_THRESHOLD:
        raise TooManyRequestsError("login_locked")

    user = await org.user_by_email(session, email)
    active = user is not None and user.status == UserStatus.ACTIVE
    stored = await repo.password_hash(session, user.id) if user is not None and active else None
    check = await verify_password(stored, password)
    if user is None or not check.ok:
        session.add(LoginAttempt(email=email, succeeded=False))
        await session.commit()
        log.info("login_failed")
        raise UnauthorizedError("invalid_credentials")

    company = await org.get_company(session, user.company_id)
    if company is None or company.status != CompanyStatus.ACTIVE:
        raise ForbiddenError("company_disabled")

    await repo.clear_failures(session, email)
    if check.needs_rehash:
        await repo.set_password_hash(session, user.id, await hash_password(password))
    signed = await _start_session(session, user, company, settings, user_agent)
    audit.record(
        session,
        action="auth.login",
        object_type="user",
        object_id=user.id,
        company_id=company.id,
        actor_id=user.id,
    )
    await session.commit()
    return signed


async def logout(session: AsyncSession, principal: Principal) -> None:
    await repo.delete_session(session, principal.session.id)
    await session.commit()


async def logout_everywhere(session: AsyncSession, principal: Principal) -> None:
    """Выход со всех устройств, включая текущее (tech-spec 7)."""
    await repo.delete_user_sessions(session, principal.user.id)
    await session.commit()


async def update_profile(
    session: AsyncSession, principal: Principal, *, name: str | None, locale: Locale | None
) -> None:
    if name is not None and not name.strip():
        raise AppError("name_required")
    org.update_profile(principal.user, name=name, locale=locale)
    await session.commit()


async def change_password(
    session: AsyncSession, principal: Principal, *, current: str, new: str
) -> None:
    """Смена пароля со знанием текущего. Остальные сессии закрываются, эта — нет.

    Если пароль меняют из-за утечки, чужие сессии должны умереть вместе со старым
    паролем; человека же не выкидываем из вкладки, в которой он стоит.
    """
    user = principal.user
    check = await verify_password(await repo.password_hash(session, user.id), current)
    if not check.ok:
        raise AppError("wrong_current_password")
    _require_strong(new)
    await repo.set_password_hash(session, user.id, await hash_password(new))
    await repo.delete_user_sessions(session, user.id, keep=principal.session.id)
    audit.record(
        session,
        action="auth.password_changed",
        object_type="user",
        object_id=user.id,
        company_id=user.company_id,
        actor_id=user.id,
    )
    await session.commit()


# --- уборка ---------------------------------------------------------------------------

# Попытки входа нужны только для блокировки (15 минут); сутки — запас на разбор
# инцидента. Дальше это просто список адресов, которым нечего делать в базе.
ATTEMPTS_RETENTION = timedelta(days=1)


async def purge_stale(session: AsyncSession) -> tuple[int, int]:
    """Старые попытки входа и истёкшие сессии. Вызывает периодическая задача воркера."""
    attempts = await repo.delete_old_attempts(session, ATTEMPTS_RETENTION)
    sessions = await repo.delete_expired_sessions(session)
    await session.commit()
    return attempts, sessions


# --- ссылки из писем ------------------------------------------------------------------


def _new_email_token(
    session: AsyncSession, user: User, purpose: TokenPurpose, created_by: uuid.UUID | None
) -> EmailToken:
    token = EmailToken(
        company_id=user.company_id, user_id=user.id, purpose=purpose, created_by=created_by
    )
    session.add(token)
    return token


async def create_invite(
    session: AsyncSession, user: User, *, created_by: uuid.UUID | None
) -> EmailToken:
    """Приглашение для пользователя в статусе «приглашён». Commit — за вызывающим.

    Токена ещё нет: его выпишет воркер при отправке (issue_token). Прежние
    неиспользованные приглашения этого пользователя отзываются.
    """
    if user.status != UserStatus.INVITED:
        raise ConflictError("conflict")
    await repo.revoke_open_tokens(session, user_id=user.id, purpose=TokenPurpose.INVITE)
    token = _new_email_token(session, user, TokenPurpose.INVITE, created_by)
    await session.flush()
    return token


async def close_access(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Отключённый участник теряет доступ сразу: сессии закрыты, ссылки отозваны (S2).

    Сессия проверяет статус пользователя на каждом запросе, но строки сессий и
    неиспользованные приглашения оставлять незачем. Commit — за вызывающим.
    """
    await repo.delete_user_sessions(session, user_id)
    for purpose in TokenPurpose:
        await repo.revoke_open_tokens(session, user_id=user_id, purpose=purpose)


async def open_invites(
    session: AsyncSession, company_id: uuid.UUID
) -> dict[uuid.UUID, datetime | None]:
    """Для таблицы участников (S2): по сроку видно «отправлено» или «просрочено»."""
    return await repo.open_invites(session, company_id)


async def revoke_invites(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Отозвать приглашения пользователя (S2, «Отозвать»). Commit — за вызывающим."""
    await repo.revoke_open_tokens(session, user_id=user_id, purpose=TokenPurpose.INVITE)


async def request_password_reset(session: AsyncSession, email: str) -> uuid.UUID | None:
    """«Забыли пароль?» (S1). Возвращает id ссылки для письма или None.

    Ответ api одинаков в обоих случаях: форма не должна выдавать, есть ли адрес.
    """
    user = await org.user_by_email(session, email)
    if user is None or user.status != UserStatus.ACTIVE:
        return None
    if await repo.token_requested_since(
        session, user_id=user.id, purpose=TokenPurpose.RESET, window=RESET_REQUEST_INTERVAL
    ):
        return None
    await repo.revoke_open_tokens(session, user_id=user.id, purpose=TokenPurpose.RESET)
    token = _new_email_token(session, user, TokenPurpose.RESET, created_by=None)
    await session.flush()
    token_id = token.id
    await session.commit()
    return token_id


async def issue_token(session: AsyncSession, token_id: uuid.UUID, settings: Settings) -> str | None:
    """Выписать сырой токен для письма. Вызывает только воркер, перед отправкой.

    Каждый вызов выписывает новый токен: прежняя ссылка из этой записи перестаёт
    работать. None — ссылка уже использована или отозвана, письмо не нужно.
    Commit — за вызывающим.
    """
    record = await repo.get_email_token(session, token_id)
    if record is None or record.used_at is not None or record.revoked_at is not None:
        return None
    raw = new_token()
    now = _now()
    ttl = (
        timedelta(days=settings.invite_ttl_days)
        if record.purpose == TokenPurpose.INVITE
        else timedelta(minutes=settings.reset_ttl_minutes)
    )
    record.token_hash = token_hash(raw)
    record.issued_at = now
    record.expires_at = now + ttl
    return raw


async def email_token_recipient(
    session: AsyncSession, token_id: uuid.UUID
) -> tuple[User, Company] | None:
    """Кому адресована ссылка. Нужно notify, чтобы собрать письмо."""
    record = await repo.get_email_token(session, token_id)
    if record is None:
        return None
    return await org.user_with_company(
        session, company_id=record.company_id, user_id=record.user_id
    )


async def _resolve(
    session: AsyncSession, raw: str, purpose: TokenPurpose
) -> tuple[EmailToken, User, Company]:
    record = await repo.email_token_by_hash(session, token_hash(raw))
    if record is None or record.purpose != purpose:
        raise NotFoundError("link_invalid")
    if record.used_at is not None:
        raise ConflictError("link_used")
    expired = "link_expired" if purpose is TokenPurpose.INVITE else "reset_link_expired"
    if record.revoked_at is not None or record.expires_at is None or record.expires_at <= _now():
        raise GoneError(expired)
    found = await org.user_with_company(
        session, company_id=record.company_id, user_id=record.user_id
    )
    if found is None or found[0].status == UserStatus.DISABLED:
        raise NotFoundError("link_invalid")
    user, company = found
    if company.status != CompanyStatus.ACTIVE:
        raise ForbiddenError("company_disabled")
    return record, user, company


@dataclass(frozen=True)
class InviteInfo:
    email: str
    name: str
    role: str
    locale: str
    company_name: str
    inviter_name: str | None
    team_names: list[str]
    expires_at: datetime


async def invite_info(session: AsyncSession, raw: str) -> InviteInfo:
    """Что показать на S1b до принятия приглашения."""
    record, user, company = await _resolve(session, raw, TokenPurpose.INVITE)
    if user.status != UserStatus.INVITED:
        raise ConflictError("link_used")
    inviter = (
        await org.get_user(session, company_id=company.id, user_id=record.created_by)
        if record.created_by
        else None
    )
    return InviteInfo(
        email=user.email,
        name=user.name,
        role=user.role,
        locale=user.locale,
        company_name=company.name,
        inviter_name=inviter.name if inviter else None,
        team_names=await org.team_names(session, company_id=company.id, user_id=user.id),
        # _resolve уже отверг ссылку без срока; `or` — только для типов.
        expires_at=record.expires_at or _now(),
    )


async def accept_invite(
    session: AsyncSession,
    raw: str,
    *,
    name: str,
    password: str,
    locale: Locale,
    settings: Settings,
    user_agent: str = "",
) -> SignedIn:
    """Создать аккаунт по приглашению и войти (S1b)."""
    record, user, company = await _resolve(session, raw, TokenPurpose.INVITE)
    if user.status != UserStatus.INVITED:
        raise ConflictError("link_used")
    if not name.strip():
        raise AppError("name_required")
    _require_strong(password)

    await repo.set_password_hash(session, user.id, await hash_password(password))
    org.activate_user(session, user, name=name, locale=locale)
    record.used_at = _now()
    signed = await _start_session(session, user, company, settings, user_agent)
    await session.commit()
    return replace(signed, invited_by=record.created_by)


async def reset_password(
    session: AsyncSession, raw: str, *, password: str, settings: Settings, user_agent: str = ""
) -> SignedIn:
    """Новый пароль по ссылке из письма. Все прежние сессии закрываются, начинается новая."""
    record, user, company = await _resolve(session, raw, TokenPurpose.RESET)
    if user.status != UserStatus.ACTIVE:
        raise NotFoundError("link_invalid")
    _require_strong(password)

    await repo.set_password_hash(session, user.id, await hash_password(password))
    org.mark_email_verified(user)
    record.used_at = _now()
    await repo.delete_user_sessions(session, user.id)
    await repo.clear_failures(session, user.email)
    signed = await _start_session(session, user, company, settings, user_agent)
    audit.record(
        session,
        action="auth.password_reset",
        object_type="user",
        object_id=user.id,
        company_id=company.id,
        actor_id=user.id,
    )
    await session.commit()
    return signed
