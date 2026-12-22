"""17.3: компания, участники, команды; заведение компании администратором Verdict (A1)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany
from verdict import admin, cli
from verdict.core.errors import AppError, ConflictError, NotFoundError, register_messages
from verdict.modules.audit.models import AuditLog
from verdict.modules.notify.models import NotificationKind
from verdict.modules.org import service as org
from verdict.modules.org.models import (
    CompanyStatus,
    Locale,
    Role,
    Team,
    TeamApprover,
    TeamMember,
    User,
    UserStatus,
)
from verdict.modules.org.permissions import APPROVER_ROLES, Permission, can, permissions_for

pytestmark = pytest.mark.stage_1


# --- заведение компании ------------------------------------------------------------


async def test_create_company_with_invited_owner(db: AsyncSession) -> None:
    created = await org.create_company(
        db, name="  Acme  ", owner_email=" Anna@Acme.COM ", owner_name="Анна", locale=Locale.EN
    )
    await db.commit()

    owner = created.owner
    assert created.company.name == "Acme"
    assert created.company.status == CompanyStatus.ACTIVE
    assert (owner.email, owner.name, owner.role, owner.locale) == (
        "anna@acme.com",
        "Анна",
        Role.OWNER,
        Locale.EN,
    )
    assert owner.status == UserStatus.INVITED
    assert owner.email_verified_at is None
    assert owner.company_id == created.company.id

    actions = await db.scalars(
        select(AuditLog.action).where(AuditLog.company_id == created.company.id)
    )
    assert sorted(actions) == ["company.created", "user.invited"]


async def test_company_name_is_unique_case_insensitive(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    await make_company(name="Acme Corp")

    with pytest.raises(ConflictError) as raised:
        await org.create_company(
            db, name="ACME corp", owner_email="other@acme.com", owner_name="Other"
        )
    assert raised.value.code == "company_name_taken"


async def test_owner_email_taken_in_another_company(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    await make_company(owner_email="boss@acme.com")

    with pytest.raises(ConflictError) as raised:
        await org.create_company(db, name="Beta", owner_email="BOSS@acme.com", owner_name="B")
    assert raised.value.code == "email_taken"


@pytest.mark.parametrize("email", ["", "bad", "a@b", "a@@b.c", "a b@c.d", "a@b..c", "@b.c"])
def test_invalid_email_rejected(email: str) -> None:
    with pytest.raises(AppError) as raised:
        org.normalize_email(email)
    assert raised.value.code == "invalid_email"


@pytest.mark.parametrize("email", ["a@corp.local", "first.last+tag@sub.example.org"])
def test_internal_and_tagged_emails_accepted(email: str) -> None:
    # У клиента в закрытом контуре почта бывает на внутреннем домене.
    assert org.normalize_email(email) == email


async def test_disable_and_enable_company(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company(name="Gamma")

    disabled = await org.set_company_status(db, name="gamma", status=CompanyStatus.DISABLED)
    await org.set_company_status(db, name="gamma", status=CompanyStatus.DISABLED)
    enabled = await org.set_company_status(db, name="GAMMA", status=CompanyStatus.ACTIVE)
    await db.commit()

    assert disabled.id == enabled.id == created.company.id
    assert enabled.status == CompanyStatus.ACTIVE
    actions = await db.scalars(
        select(AuditLog.action)
        .where(AuditLog.object_id == created.company.id)
        .order_by(AuditLog.created_at, AuditLog.id)
    )
    # Повторное отключение уже отключённой компании в журнал не пишется.
    assert list(actions) == ["company.created", "company.disabled", "company.enabled"]


async def test_set_status_of_unknown_company(db: AsyncSession) -> None:
    with pytest.raises(NotFoundError):
        await org.set_company_status(db, name="nope", status=CompanyStatus.DISABLED)


# --- целостность в базе ---------------------------------------------------------------


async def insert(db: AsyncSession, row: object) -> None:
    """Вставка в savepoint: нарушение ограничения откатывает только её, не весь тест."""
    async with db.begin_nested():
        db.add(row)
        await db.flush()


async def test_team_cannot_link_user_of_another_company(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    a, b = await make_company(), await make_company()
    team = Team(company_id=a.company.id, name="Growth")
    db.add(team)
    await db.flush()

    # Код сервиса такого не сделает; база не даёт даже при ошибке в коде.
    for link in (TeamMember, TeamApprover):
        with pytest.raises(IntegrityError):
            await insert(db, link(team_id=team.id, user_id=b.owner.id, company_id=a.company.id))


async def test_team_name_unique_per_company(db: AsyncSession, make_company: MakeCompany) -> None:
    a, b = await make_company(), await make_company()
    db.add_all(
        [Team(company_id=a.company.id, name="Growth"), Team(company_id=b.company.id, name="Growth")]
    )
    await db.flush()

    with pytest.raises(IntegrityError):
        await insert(db, Team(company_id=a.company.id, name="GROWTH"))


async def test_email_stored_lowercase_only(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()

    user = User(company_id=created.company.id, email="Mixed@Case.com", role=Role.PRODUCT)
    with pytest.raises(IntegrityError, match="email_lower"):
        await insert(db, user)


@pytest.mark.parametrize(
    ("column", "value"), [("role", "admin"), ("status", "deleted"), ("locale", "de")]
)
async def test_user_enums_checked_by_database(
    db: AsyncSession, make_company: MakeCompany, column: str, value: str
) -> None:
    created = await make_company()

    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            await db.execute(
                text(f"UPDATE users SET {column} = :value WHERE id = :id"),  # noqa: S608
                {"value": value, "id": created.owner.id},
            )


# --- права (раздел 16) -----------------------------------------------------------------

# Ожидание записано по таблице раздела 16, а не скопировано из MATRIX: тест
# сверяет код с ТЗ. Новые строки раздела добавляются на своих этапах.
SECTION_16 = {
    Permission.VIEW_COMPANY_SETTINGS: {Role.OWNER, Role.ANALYST, Role.PRODUCT},
    Permission.MANAGE_MEMBERS: {Role.OWNER},
    Permission.MANAGE_TEAMS: {Role.OWNER},
    Permission.EDIT_COMPANY_CONTEXT: {Role.OWNER, Role.ANALYST},
    # Строка «Создавать и менять подключения к хранилищу» появилась на этапе 2,
    # но таблица раздела 16 одна — и сверяется она целиком.
    Permission.MANAGE_CONNECTIONS: {Role.OWNER, Role.ANALYST},
    # Правило 15.1: «запрос не выполняется без решения человека с правом».
    # Строки в таблице раздела 16 пока нет — добавить при следующей правке ТЗ.
    Permission.CONFIRM_QUERY_COST: {Role.OWNER, Role.ANALYST},
    # «Создавать и менять метрики, примеры запросов»: владелец и аналитик,
    # продакт — «Предлагать» (строка появилась в работе на этапе 3).
    Permission.MANAGE_CATALOG: {Role.OWNER, Role.ANALYST},
    Permission.PROPOSE_CATALOG: {Role.PRODUCT},
    # «Отмечать SQL метрики / примера проверенным»: у владельца прочерк.
    Permission.VERIFY_CATALOG_SQL: {Role.ANALYST},
    # «Создавать тесты, вести дизайн» — все три роли (строка этапа 4).
    Permission.MANAGE_TESTS: {Role.OWNER, Role.ANALYST, Role.PRODUCT},
    # «Смотреть тесты»: все три роли, разница — чьи команды видно, и её держит
    # сервис тестов, а не матрица.
    Permission.VIEW_TESTS: {Role.OWNER, Role.ANALYST, Role.PRODUCT},
    # «Брать в работу, одобрять, возвращать» (строка этапа 5): у продакта прочерк,
    # «одобряющий команды, не автор» держит сервис.
    Permission.REVIEW_TESTS: {Role.OWNER, Role.ANALYST},
    Permission.RUN_ANY_TEST: {Role.OWNER, Role.ANALYST},
    Permission.RUN_ANALYSIS: {Role.OWNER, Role.ANALYST, Role.PRODUCT},
    Permission.CONFIRM_DEVIATIONS: {Role.ANALYST},
}


@pytest.mark.parametrize("permission", list(Permission))
@pytest.mark.parametrize("role", list(Role))
def test_permission_matrix_matches_section_16(role: Role, permission: Permission) -> None:
    assert can(role, permission) is (role in SECTION_16[permission])


def test_permissions_for_role() -> None:
    assert permissions_for(Role.PRODUCT) == [
        Permission.VIEW_COMPANY_SETTINGS,
        Permission.PROPOSE_CATALOG,
        Permission.MANAGE_TESTS,
        Permission.VIEW_TESTS,
        Permission.RUN_ANALYSIS,
    ]
    # У владельца не все права: «проверено» подписывает аналитик, отклонения
    # от плана подтверждает проверяющий (раздел 16).
    assert set(permissions_for(Role.OWNER)) == set(Permission) - {
        Permission.PROPOSE_CATALOG,
        Permission.VERIFY_CATALOG_SQL,
        Permission.CONFIRM_DEVIATIONS,
    }


def test_product_cannot_be_approver() -> None:
    assert frozenset({Role.OWNER, Role.ANALYST}) == APPROVER_ROLES


# --- тексты ошибок -------------------------------------------------------------------


def test_error_code_registered_twice_with_other_text_fails() -> None:
    with pytest.raises(ValueError, match="twice"):
        register_messages({"email_taken": {"ru": "другое", "en": "other"}})


def test_error_code_needs_both_languages() -> None:
    with pytest.raises(ValueError, match="ru and en"):
        register_messages({"some_new_code": {"ru": "только русский"}})


# --- команда verdict company -----------------------------------------------------------


async def test_admin_create_and_disable(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    out, notification = await admin.create_company(
        sessions, name="Delta", owner_email="ceo@delta.io", owner_name="CEO", locale=Locale.RU
    )
    status = await admin.set_company_status(sessions, name="Delta", status=CompanyStatus.DISABLED)

    assert "company Delta" in out
    # Письмо владельцу поставлено в очередь той же командой (этап 1, шаг 3).
    assert notification.kind == NotificationKind.INVITE
    assert "owner ceo@delta.io" in out
    assert status.endswith(": disabled")
    owner = await org.user_by_email(db, "CEO@delta.io")
    assert owner is not None
    assert owner.status == UserStatus.INVITED


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (
            [
                *["company", "create", "--name", "Acme", "--owner-email", "a@acme.com"],
                *["--owner-name", "Anna", "--locale", "en"],
            ],
            ("create", {"name": "Acme", "owner_email": "a@acme.com", "owner_name": "Anna"}),
        ),
        (["company", "disable", "--name", "Acme"], ("status", CompanyStatus.DISABLED)),
        (["company", "enable", "--name", "Acme"], ("status", CompanyStatus.ACTIVE)),
    ],
)
def test_cli_company_commands(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], expected: tuple[str, Any]
) -> None:
    calls: list[tuple[str, Any]] = []

    async def fake_create(**kwargs: Any) -> int:
        calls.append(("create", kwargs))
        return 0

    async def fake_status(*, name: str, status: CompanyStatus) -> int:
        calls.append(("status", status))
        return 0

    monkeypatch.setattr(admin, "run_create", fake_create)
    monkeypatch.setattr(admin, "run_set_status", fake_status)

    with pytest.raises(SystemExit) as exited:
        cli.main(argv)

    assert exited.value.code == 0
    [(kind, payload)] = calls
    assert kind == expected[0]
    if kind == "create":
        assert payload["locale"] is Locale.EN
        assert {k: payload[k] for k in expected[1]} == expected[1]
    else:
        assert payload is expected[1]
