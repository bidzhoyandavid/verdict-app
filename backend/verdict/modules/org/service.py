"""Публичный интерфейс модуля org для других модулей и CLI."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import AppError, ConflictError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.org import repo
from verdict.modules.org.models import Company, CompanyStatus, Locale, Role, User, UserStatus

register_messages(
    {
        "company_name_taken": {
            "ru": "Компания с таким названием уже есть.",
            "en": "A company with this name already exists.",
        },
        "email_taken": {
            "ru": "Эта почта уже используется в Verdict.",
            "en": "This email is already used in Verdict.",
        },
        "invalid_email": {"ru": "Некорректная почта.", "en": "Invalid email address."},
    }
)

# Нарочно простая проверка: настоящая проверка почты — письмо со ссылкой. Библиотечные
# валидаторы отвергают внутренние домены (`corp.local`), а у клиента в закрытом
# контуре почта бывает именно такой.
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+")


def normalize_email(raw: str) -> str:
    """Почта в нижнем регистре; некорректная — ошибка `invalid_email`."""
    email = raw.strip().lower()
    if len(email) > 254 or not _EMAIL.fullmatch(email):
        raise AppError("invalid_email")
    return email


@dataclass(frozen=True)
class NewCompany:
    company: Company
    owner: User


async def create_company(
    session: AsyncSession,
    *,
    name: str,
    owner_email: str,
    owner_name: str,
    locale: Locale = Locale.RU,
) -> NewCompany:
    """Компания и её владелец в статусе «приглашён» (ТЗ 6.1, A1).

    Только для администратора Verdict (команда `verdict company create`).
    Приглашение владельцу выписывает модуль auth. Commit — за вызывающим.
    """
    name = name.strip()
    email = normalize_email(owner_email)
    if await repo.company_name_taken(session, name):
        raise ConflictError("company_name_taken")
    if await repo.user_by_email(session, email) is not None:
        raise ConflictError("email_taken")

    company = Company(name=name)
    session.add(company)
    await session.flush()
    owner = User(
        company_id=company.id,
        email=email,
        name=owner_name.strip(),
        role=Role.OWNER,
        locale=locale,
        status=UserStatus.INVITED,
    )
    session.add(owner)
    await session.flush()

    audit.record(
        session,
        action="company.created",
        object_type="company",
        object_id=company.id,
        company_id=company.id,
        details={"name": name},
    )
    audit.record(
        session,
        action="user.invited",
        object_type="user",
        object_id=owner.id,
        company_id=company.id,
        details={"role": Role.OWNER},
    )
    return NewCompany(company=company, owner=owner)


async def get_company(session: AsyncSession, company_id: uuid.UUID) -> Company | None:
    return await repo.get_company(session, company_id)


async def set_company_status(session: AsyncSession, *, name: str, status: CompanyStatus) -> Company:
    """Отключить или вернуть доступ компании (администратор Verdict, S1). Данные остаются."""
    company = await repo.company_by_name(session, name.strip())
    if company is None:
        raise NotFoundError()
    if company.status != status:
        audit.record(
            session,
            action=f"company.{'disabled' if status is CompanyStatus.DISABLED else 'enabled'}",
            object_type="company",
            object_id=company.id,
            company_id=company.id,
        )
        company.status = status
    return company


async def user_by_email(session: AsyncSession, email: str) -> User | None:
    """Поиск для входа и сброса пароля — по всей базе: почта уникальна в Verdict."""
    return await repo.user_by_email(session, email.strip().lower())


async def get_user(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> User | None:
    return await repo.get_user(session, company_id=company_id, user_id=user_id)


async def user_with_company(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[User, Company] | None:
    """Пользователь и его компания одним запросом: auth проверяет обоих на каждом запросе."""
    return await repo.user_with_company(session, company_id=company_id, user_id=user_id)


async def team_names(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> list[str]:
    return await repo.team_names_of(session, company_id=company_id, user_id=user_id)


def mark_email_verified(user: User) -> None:
    """Переход по ссылке из письма доказывает владение ящиком (A2)."""
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)


def activate_user(session: AsyncSession, user: User, *, name: str, locale: Locale) -> None:
    """Приглашённый принял приглашение (S1b). Commit — за вызывающим."""
    user.name = name.strip()
    user.locale = locale
    user.status = UserStatus.ACTIVE
    mark_email_verified(user)
    audit.record(
        session,
        action="user.joined",
        object_type="user",
        object_id=user.id,
        company_id=user.company_id,
        actor_id=user.id,
    )


def update_profile(user: User, *, name: str | None = None, locale: Locale | None = None) -> None:
    """Имя и язык (A7) меняет сам пользователь; в журнал не пишется — это не данные компании."""
    if name is not None:
        user.name = name.strip()
    if locale is not None:
        user.locale = locale
