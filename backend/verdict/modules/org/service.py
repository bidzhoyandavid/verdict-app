"""Публичный интерфейс модуля org для других модулей и CLI."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import AppError, ConflictError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.org import repo, team_key
from verdict.modules.org.models import (
    Company,
    CompanyStatus,
    Locale,
    Role,
    Team,
    TeamMember,
    User,
    UserStatus,
)
from verdict.modules.org.permissions import APPROVER_ROLES, MATRIX, Permission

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
        "email_in_company": {
            "ru": "Этот человек уже в вашей компании.",
            "en": "This person is already in your company.",
        },
        "emails_required": {
            "ru": "Укажите хотя бы одну почту.",
            "en": "Enter at least one email address.",
        },
        "last_owner": {
            "ru": "В компании должен остаться хотя бы один владелец.",
            "en": "A company must keep at least one owner.",
        },
        "not_invited": {
            "ru": "Приглашение уже принято или отозвано.",
            "en": "This invitation has already been accepted or revoked.",
        },
        "not_approver": {
            "ru": "Одобрять тесты может владелец или аналитик.",
            "en": "Only an owner or an analyst can approve tests.",
        },
        "team_not_found": {"ru": "Команда не найдена.", "en": "Team not found."},
        "team_name_required": {"ru": "Укажите название команды.", "en": "Enter a team name."},
        "team_key_invalid": {
            "ru": "Сокращение — от 2 до 5 латинских букв или цифр, первая — буква. Например, GR.",
            "en": "The key is 2 to 5 Latin letters or digits, starting with a letter. E.g. GR.",
        },
        "team_key_taken": {
            "ru": "Такое сокращение уже у другой команды. Выберите другое.",
            "en": "Another team already uses this key. Choose a different one.",
        },
        "team_name_taken": {
            "ru": "Команда с таким названием уже есть.",
            "en": "A team with this name already exists.",
        },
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


async def is_company_active(session: AsyncSession, company_id: uuid.UUID) -> bool:
    company = await repo.get_company(session, company_id)
    return company is not None and company.status == CompanyStatus.ACTIVE


async def company_zone(session: AsyncSession, company_id: uuid.UUID) -> ZoneInfo:
    """Пояс, по которому у компании начинаются сутки и рабочие дни."""
    company = await repo.get_company(session, company_id)
    if company is None:
        raise NotFoundError("company")
    return ZoneInfo(company.timezone)


async def active_user_ids_with(
    session: AsyncSession, company_id: uuid.UUID, permission: Permission
) -> list[uuid.UUID]:
    """Действующие люди, чья роль даёт право: кому слать «нужно ваше действие»."""
    return await repo.active_user_ids(session, company_id, MATRIX[permission])


async def active_owner_ids(session: AsyncSession, company_id: uuid.UUID) -> list[uuid.UUID]:
    """Действующие владельцы: им уходят напоминания компании."""
    return await repo.active_owner_ids(session, company_id)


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


async def team_ids_of(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> list[uuid.UUID]:
    """Команды участника: по ним фильтруется, какие тесты он видит (раздел 16)."""
    return await repo.team_ids_of(session, company_id=company_id, user_id=user_id)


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


# --- участники (S2, S2b-2) --------------------------------------------------------------


@dataclass(frozen=True)
class MemberView:
    """Строка таблицы участников. Команды — названиями: фронт показывает их как есть."""

    user: User
    team_ids: list[uuid.UUID]
    approver_team_ids: list[uuid.UUID]


async def list_members(session: AsyncSession, company_id: uuid.UUID) -> list[MemberView]:
    users = await repo.list_users(session, company_id)
    members = _group(await repo.team_links(session, company_id, approvers=False))
    approvers = _group(await repo.team_links(session, company_id, approvers=True))
    return [
        MemberView(
            user=user,
            team_ids=members.get(user.id, []),
            approver_team_ids=approvers.get(user.id, []),
        )
        for user in users
    ]


def _group(links: list[tuple[uuid.UUID, uuid.UUID]]) -> dict[uuid.UUID, list[uuid.UUID]]:
    grouped: dict[uuid.UUID, list[uuid.UUID]] = {}
    for team_id, user_id in links:
        grouped.setdefault(user_id, []).append(team_id)
    return grouped


async def _known_teams(
    session: AsyncSession, company_id: uuid.UUID, team_ids: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """Проверяет, что все команды — этой компании: чужой id не должен проходить молча."""
    wanted = list(dict.fromkeys(team_ids))
    if not wanted:
        return []
    found = {team.id for team in await repo.list_teams(session, company_id)}
    missing = [team_id for team_id in wanted if team_id not in found]
    if missing:
        raise NotFoundError("team_not_found")
    return wanted


async def invite_members(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    emails: Sequence[str],
    role: Role,
    team_ids: Sequence[uuid.UUID],
    locale: Locale,
    actor_id: uuid.UUID,
) -> list[User]:
    """Создаёт приглашённых пользователей (S2b-2). Письма ставит router. Commit — за ним же.

    Почта уникальна во всём Verdict, поэтому занятая почта — ошибка, а не тихое
    присоединение к компании: иначе приглашение уводило бы человека из его фирмы.
    """
    teams = await _known_teams(session, company_id, team_ids)
    normalized = list(dict.fromkeys(normalize_email(email) for email in emails))
    if not normalized:
        raise AppError("emails_required")

    created: list[User] = []
    for email in normalized:
        existing = await repo.user_by_email(session, email)
        if existing is not None:
            raise ConflictError(
                "email_in_company" if existing.company_id == company_id else "email_taken",
                details={"email": email},
            )
        user = User(
            company_id=company_id,
            email=email,
            name="",
            role=role,
            locale=locale,
            status=UserStatus.INVITED,
        )
        session.add(user)
        await session.flush()
        for team_id in teams:
            session.add(TeamMember(team_id=team_id, user_id=user.id, company_id=company_id))
        audit.record(
            session,
            action="user.invited",
            object_type="user",
            object_id=user.id,
            company_id=company_id,
            actor_id=actor_id,
            details={"role": role.value, "teams": len(teams)},
        )
        created.append(user)
    await session.flush()
    return created


async def require_member(
    session: AsyncSession, *, company_id: uuid.UUID, user_id: uuid.UUID
) -> User:
    user = await repo.get_user(session, company_id=company_id, user_id=user_id)
    if user is None:
        raise NotFoundError()
    return user


async def update_member(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    user_id: uuid.UUID,
    role: Role | None,
    team_ids: Sequence[uuid.UUID] | None,
    actor_id: uuid.UUID,
) -> User:
    """Роль и команды участника (S2). Commit — за вызывающим."""
    user = await require_member(session, company_id=company_id, user_id=user_id)
    changes: dict[str, object] = {}

    if role is not None and role != user.role:
        await _check_owner_remains(session, company_id, user, new_role=role)
        user.role = role
        changes["role"] = role.value
        if role not in APPROVER_ROLES:
            # Продакт не одобряет тесты (раздел 16): снимаем его со всех команд.
            await repo.drop_approver(session, company_id=company_id, user_id=user.id)

    if team_ids is not None:
        teams = await _known_teams(session, company_id, team_ids)
        await repo.set_user_teams(session, company_id=company_id, user_id=user.id, team_ids=teams)
        changes["teams"] = len(teams)

    if changes:
        audit.record(
            session,
            action="user.updated",
            object_type="user",
            object_id=user.id,
            company_id=company_id,
            actor_id=actor_id,
            details=changes,
        )
    return user


async def _check_owner_remains(
    session: AsyncSession,
    company_id: uuid.UUID,
    user: User,
    *,
    new_role: Role | None = None,
    disabling: bool = False,
) -> None:
    """В компании всегда есть хотя бы один действующий владелец (S2, проверки).

    Иначе компания остаётся без того, кто может приглашать и чинить доступ, —
    и чинить её пришлось бы администратору Verdict руками.
    """
    if user.role != Role.OWNER or user.status != UserStatus.ACTIVE:
        return
    losing_owner = disabling or (new_role is not None and new_role != Role.OWNER)
    if not losing_owner:
        return
    if await repo.active_owners(session, company_id, exclude=user.id) == 0:
        raise ConflictError("last_owner")


async def set_member_status(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    user_id: uuid.UUID,
    disabled: bool,
    actor_id: uuid.UUID,
) -> User:
    """Отключение доступа — мягкое: авторство тестов и история остаются (S2)."""
    user = await require_member(session, company_id=company_id, user_id=user_id)
    if disabled:
        await _check_owner_remains(session, company_id, user, disabling=True)
        if user.status == UserStatus.DISABLED:
            return user
        user.status = UserStatus.DISABLED
        user.disabled_at = datetime.now(UTC)
    else:
        if user.status != UserStatus.DISABLED:
            return user
        # Не принявший приглашение возвращается в «приглашён», а не в «активен»:
        # пароля у него всё ещё нет.
        user.status = (
            UserStatus.ACTIVE if user.email_verified_at is not None else UserStatus.INVITED
        )
        user.disabled_at = None
    audit.record(
        session,
        action="user.disabled" if disabled else "user.enabled",
        object_type="user",
        object_id=user.id,
        company_id=company_id,
        actor_id=actor_id,
    )
    return user


async def mark_invite_revoked(
    session: AsyncSession, *, company_id: uuid.UUID, user: User, actor_id: uuid.UUID
) -> None:
    """Приглашение отозвано (S2): сам токен отзывает auth, здесь — статус и журнал."""
    if user.status != UserStatus.INVITED:
        raise ConflictError("not_invited")
    user.status = UserStatus.DISABLED
    user.disabled_at = datetime.now(UTC)
    audit.record(
        session,
        action="user.invite_revoked",
        object_type="user",
        object_id=user.id,
        company_id=company_id,
        actor_id=actor_id,
    )


# --- команды (S2b-1, S2b-3) --------------------------------------------------------------


@dataclass(frozen=True)
class TeamView:
    team: Team
    member_count: int
    approver_ids: list[uuid.UUID]


async def list_teams(session: AsyncSession, company_id: uuid.UUID) -> list[TeamView]:
    teams = await repo.list_teams(session, company_id)
    counts = await repo.team_member_counts(session, company_id)
    approvers: dict[uuid.UUID, list[uuid.UUID]] = {}
    for team_id, user_id in await repo.team_links(session, company_id, approvers=True):
        approvers.setdefault(team_id, []).append(user_id)
    return [
        TeamView(
            team=team,
            member_count=counts.get(team.id, 0),
            approver_ids=approvers.get(team.id, []),
        )
        for team in teams
    ]


async def require_team(session: AsyncSession, *, company_id: uuid.UUID, team_id: uuid.UUID) -> Team:
    team = await repo.get_team(session, company_id=company_id, team_id=team_id)
    if team is None:
        raise NotFoundError("team_not_found")
    return team


async def _check_approvers(
    session: AsyncSession, company_id: uuid.UUID, approver_ids: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """Одобрять может владелец или аналитик, и только действующий участник (раздел 16)."""
    wanted = list(dict.fromkeys(approver_ids))
    found = {user.id: user for user in await repo.users_by_ids(session, company_id, wanted)}
    for user_id in wanted:
        user = found.get(user_id)
        if user is None:
            raise NotFoundError()
        if Role(user.role) not in APPROVER_ROLES or user.status == UserStatus.DISABLED:
            raise AppError("not_approver", details={"user_id": str(user_id)})
    return wanted


async def lock_team(session: AsyncSession, *, company_id: uuid.UUID, team_id: uuid.UUID) -> Team:
    """Команда под блокировкой: номера тестов внутри неё выдаются по очереди."""
    team = await repo.lock_team(session, company_id=company_id, team_id=team_id)
    if team is None:
        raise NotFoundError("team_not_found")
    return team


async def _free_key(
    session: AsyncSession, *, company_id: uuid.UUID, key: str, exclude: uuid.UUID | None = None
) -> str:
    """Сокращение, которое ввёл человек: по форме и не занятое другой командой."""
    wanted = key.strip().upper()
    if not re.fullmatch(team_key.KEY_PATTERN, wanted):
        raise AppError("team_key_invalid")
    teams = await repo.list_teams(session, company_id)
    if any(team.key == wanted and team.id != exclude for team in teams):
        raise ConflictError("team_key_taken")
    return wanted


async def create_team(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    name: str,
    description: str,
    approver_ids: Sequence[uuid.UUID],
    actor_id: uuid.UUID,
    key: str = "",
) -> Team:
    """Новая команда (S2b-1). Одобряющих можно назначить позже — тогда тесты не отправить."""
    name = name.strip()
    if not name:
        raise AppError("team_name_required")
    if await repo.team_name_taken(session, company_id=company_id, name=name):
        raise ConflictError("team_name_taken")
    approvers = await _check_approvers(session, company_id, approver_ids)

    if key.strip():
        key = await _free_key(session, company_id=company_id, key=key)
    else:
        taken = {team.key for team in await repo.list_teams(session, company_id)}
        key = team_key.suggest(name, taken)

    team = Team(company_id=company_id, name=name, key=key, description=description.strip())
    session.add(team)
    await session.flush()
    await repo.set_team_links(
        session, company_id=company_id, team_id=team.id, user_ids=approvers, approvers=True
    )
    audit.record(
        session,
        action="team.created",
        object_type="team",
        object_id=team.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"name": name, "approvers": len(approvers)},
    )
    return team


async def update_team(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    team_id: uuid.UUID,
    name: str | None,
    description: str | None,
    approver_ids: Sequence[uuid.UUID] | None,
    actor_id: uuid.UUID,
    key: str | None = None,
) -> Team:
    team = await require_team(session, company_id=company_id, team_id=team_id)
    changes: dict[str, object] = {}
    if name is not None and name.strip() != team.name:
        new_name = name.strip()
        if not new_name:
            raise AppError("team_name_required")
        if await repo.team_name_taken(
            session, company_id=company_id, name=new_name, exclude=team.id
        ):
            raise ConflictError("team_name_taken")
        team.name = new_name
        changes["name"] = new_name
    if key is not None and key.strip().upper() != team.key:
        # Прежние номера остаются как были: новое сокращение — для новых тестов.
        team.key = await _free_key(session, company_id=company_id, key=key, exclude=team.id)
        changes["key"] = team.key
    if description is not None:
        team.description = description.strip()
        changes["description"] = True
    if approver_ids is not None:
        approvers = await _check_approvers(session, company_id, approver_ids)
        await repo.set_team_links(
            session, company_id=company_id, team_id=team.id, user_ids=approvers, approvers=True
        )
        changes["approvers"] = len(approvers)
    if changes:
        audit.record(
            session,
            action="team.updated",
            object_type="team",
            object_id=team.id,
            company_id=company_id,
            actor_id=actor_id,
            details=changes,
        )
    return team


async def set_team_members(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    team_id: uuid.UUID,
    user_ids: Sequence[uuid.UUID],
    actor_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Состав команды целиком (S2b-3). Вышедшие перестают быть одобряющими этой команды."""
    team = await require_team(session, company_id=company_id, team_id=team_id)
    wanted = list(dict.fromkeys(user_ids))
    found = {user.id for user in await repo.users_by_ids(session, company_id, wanted)}
    if set(wanted) - found:
        raise NotFoundError()
    await repo.set_team_links(
        session, company_id=company_id, team_id=team.id, user_ids=wanted, approvers=False
    )
    approvers = [
        user_id
        for team_link, user_id in await repo.team_links(session, company_id, approvers=True)
        if team_link == team.id and user_id in found
    ]
    await repo.set_team_links(
        session, company_id=company_id, team_id=team.id, user_ids=approvers, approvers=True
    )
    audit.record(
        session,
        action="team.members_changed",
        object_type="team",
        object_id=team.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"members": len(wanted)},
    )
    return wanted


async def team_members(
    session: AsyncSession, *, company_id: uuid.UUID, team_id: uuid.UUID
) -> tuple[list[User], set[uuid.UUID]]:
    """Участники команды и те из них, кто одобряет её тесты (S2b-3)."""
    member_ids = [
        user_id
        for team_link, user_id in await repo.team_links(session, company_id, approvers=False)
        if team_link == team_id
    ]
    approver_ids = {
        user_id
        for team_link, user_id in await repo.team_links(session, company_id, approvers=True)
        if team_link == team_id
    }
    users = await repo.users_by_ids(session, company_id, member_ids)
    users.sort(key=lambda user: (user.name.lower(), user.email))
    return users, approver_ids


async def active_approver_ids(
    session: AsyncSession, *, company_id: uuid.UUID, team_id: uuid.UUID
) -> list[uuid.UUID]:
    """Кто сейчас может проверять тесты команды (правило 15.4).

    Приглашённый, но не вошедший, и отключённый — не в счёт: тест, отправленный
    им, никто бы не взял.
    """
    users, approver_ids = await team_members(session, company_id=company_id, team_id=team_id)
    return [
        user.id for user in users if user.id in approver_ids and user.status == UserStatus.ACTIVE
    ]


# --- контекст компании (A6) ---------------------------------------------------------------


async def update_company_context(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    context: dict[str, Any],
    actor_id: uuid.UUID,
) -> Company:
    """Контекст уходит ассистенту во всех шагах, поэтому правка — событие журнала."""
    company = await repo.get_company(session, company_id)
    if company is None:
        raise NotFoundError()
    company.context = context
    audit.record(
        session,
        action="company.context_updated",
        object_type="company",
        object_id=company.id,
        company_id=company.id,
        actor_id=actor_id,
        # Текст контекста в журнал не пишем — только то, какие поля заполнены.
        details={"fields": sorted(key for key, value in context.items() if value)},
    )
    return company


async def update_company_timezone(
    session: AsyncSession, *, company_id: uuid.UUID, timezone: str, actor_id: uuid.UUID
) -> Company:
    """Пояс компании: от него зависит, в какой момент тест пора анализировать."""
    company = await repo.get_company(session, company_id)
    if company is None:
        raise NotFoundError()
    before, company.timezone = company.timezone, timezone
    audit.record(
        session,
        action="company.timezone_updated",
        object_type="company",
        object_id=company.id,
        company_id=company.id,
        actor_id=actor_id,
        details={"from": before, "to": timezone},
    )
    return company
