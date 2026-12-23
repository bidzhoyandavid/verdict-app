"""API компании, участников и команд (этап 1, шаг 4).

Два обязательных набора на каждый эндпоинт (CLAUDE.md): права ролей из матрицы
раздела 16 и изоляция компаний.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import PASSWORD, MakeCompany, MakeUser, csrf
from verdict.core.errors import AppError
from verdict.modules.auth import repo as auth_repo
from verdict.modules.auth import service as auth
from verdict.modules.auth.models import EmailToken, TokenPurpose
from verdict.modules.auth.security import hash_password
from verdict.modules.notify import service as notify
from verdict.modules.notify.mailer import MemoryMailer
from verdict.modules.notify.models import Notification, NotificationKind
from verdict.modules.org import repo as org_repo
from verdict.modules.org import service as org
from verdict.modules.org.models import (
    Locale,
    Role,
    Team,
    TeamApprover,
    TeamMember,
    User,
    UserStatus,
)
from verdict.modules.org.permissions import MATRIX, Permission

pytestmark = pytest.mark.stage_1

API = "/api/v1"


@dataclass
class Fixture:
    """Компания с тремя ролями и одной командой — общая основа для проверок."""

    company_id: uuid.UUID
    owner: User
    analyst: User
    product: User
    team: Team


async def _make_fixture(
    db: AsyncSession, make_company: MakeCompany, make_user: MakeUser
) -> Fixture:
    created = await make_company()
    owner = created.owner
    org.activate_user(db, owner, name="Owner", locale=Locale.RU)
    await auth_repo.set_password_hash(db, owner.id, await hash_password(PASSWORD))
    analyst = await make_user(company_id=created.company.id, role=Role.ANALYST)
    product = await make_user(company_id=created.company.id, role=Role.PRODUCT)
    team = Team(company_id=created.company.id, name="Growth")
    db.add(team)
    await db.flush()
    db.add(TeamMember(team_id=team.id, user_id=product.id, company_id=created.company.id))
    db.add(TeamApprover(team_id=team.id, user_id=analyst.id, company_id=created.company.id))
    db.add(TeamMember(team_id=team.id, user_id=analyst.id, company_id=created.company.id))
    await db.commit()
    return Fixture(
        company_id=created.company.id, owner=owner, analyst=analyst, product=product, team=team
    )


@pytest.fixture
async def org_fixture(db: AsyncSession, make_company: MakeCompany, make_user: MakeUser) -> Fixture:
    return await _make_fixture(db, make_company, make_user)


async def sign_in(api: AsyncClient, user: User) -> None:
    response = await api.post(f"{API}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text


async def call(api: AsyncClient, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return await api.request(method, f"{API}{path}", json=body, headers=csrf(api))


def _endpoints(fixture: Fixture) -> list[tuple[str, str, dict[str, Any] | None, Permission]]:
    """Каждый эндпоинт шага 4 с правом, которое он требует."""
    member = str(fixture.product.id)
    team = str(fixture.team.id)
    return [
        ("GET", "/company", None, Permission.VIEW_COMPANY_SETTINGS),
        (
            "PUT",
            "/company/context",
            {"business": "Доставка", "data_notes": "События в ClickHouse"},
            Permission.EDIT_COMPANY_CONTEXT,
        ),
        (
            "PUT",
            "/company/timezone",
            {"timezone": "Asia/Yerevan"},
            Permission.EDIT_COMPANY_CONTEXT,
        ),
        ("GET", "/members", None, Permission.VIEW_COMPANY_SETTINGS),
        (
            "POST",
            "/members/invite",
            {
                "emails": [f"new-{uuid.uuid4().hex[-8:]}@example.com"],
                "role": "product",
                "team_ids": [],
                "locale": "ru",
            },
            Permission.MANAGE_MEMBERS,
        ),
        ("PATCH", f"/members/{member}", {"team_ids": []}, Permission.MANAGE_MEMBERS),
        ("POST", f"/members/{member}/disable", None, Permission.MANAGE_MEMBERS),
        ("POST", f"/members/{member}/enable", None, Permission.MANAGE_MEMBERS),
        ("GET", "/teams", None, Permission.VIEW_COMPANY_SETTINGS),
        (
            "POST",
            "/teams",
            {"name": f"Team {uuid.uuid4().hex[-6:]}", "description": "", "approver_ids": []},
            Permission.MANAGE_TEAMS,
        ),
        ("GET", f"/teams/{team}", None, Permission.VIEW_COMPANY_SETTINGS),
        ("PATCH", f"/teams/{team}", {"description": "новое"}, Permission.MANAGE_TEAMS),
        ("PUT", f"/teams/{team}/members", {"user_ids": []}, Permission.MANAGE_TEAMS),
    ]


# --- права ролей (раздел 16) -------------------------------------------------------------


@pytest.mark.parametrize("role", list(Role))
async def test_every_endpoint_follows_permission_matrix(
    api: AsyncClient, org_fixture: Fixture, role: Role
) -> None:
    user = {
        Role.OWNER: org_fixture.owner,
        Role.ANALYST: org_fixture.analyst,
        Role.PRODUCT: org_fixture.product,
    }[role]
    await sign_in(api, user)

    for method, path, body, permission in _endpoints(org_fixture):
        response = await call(api, method, path, body)
        allowed = role in MATRIX[permission]
        if allowed:
            assert response.status_code < 400, f"{method} {path} для {role}: {response.text}"
        else:
            assert response.status_code == 403, f"{method} {path} для {role}: {response.text}"
            assert response.json()["code"] == "forbidden"


async def test_every_endpoint_requires_sign_in(api: AsyncClient, org_fixture: Fixture) -> None:
    for method, path, body, _ in _endpoints(org_fixture):
        response = await call(api, method, path, body)
        assert response.status_code == 401, f"{method} {path}: {response.text}"


async def test_changing_endpoints_require_csrf(api: AsyncClient, org_fixture: Fixture) -> None:
    await sign_in(api, org_fixture.owner)
    for method, path, body, _ in _endpoints(org_fixture):
        if method == "GET":
            continue
        response = await api.request(method, f"{API}{path}", json=body)
        assert response.status_code == 403, f"{method} {path}: {response.text}"
        assert response.json()["code"] == "csrf_failed"


# --- изоляция компаний ---------------------------------------------------------------


async def test_other_company_objects_are_invisible(
    db: AsyncSession, api: AsyncClient, make_company: MakeCompany, make_user: MakeUser
) -> None:
    mine = await _make_fixture(db, make_company, make_user)
    theirs = await _make_fixture(db, make_company, make_user)
    await sign_in(api, mine.owner)

    cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("PATCH", f"/members/{theirs.product.id}", {"team_ids": []}),
        ("POST", f"/members/{theirs.product.id}/disable", None),
        ("POST", f"/members/{theirs.product.id}/enable", None),
        ("POST", f"/members/{theirs.product.id}/invite/resend", None),
        ("POST", f"/members/{theirs.product.id}/invite/revoke", None),
        ("GET", f"/teams/{theirs.team.id}", None),
        ("PATCH", f"/teams/{theirs.team.id}", {"description": "чужое"}),
        ("PUT", f"/teams/{theirs.team.id}/members", {"user_ids": []}),
        ("PATCH", f"/members/{mine.product.id}", {"team_ids": [str(theirs.team.id)]}),
        ("PUT", f"/teams/{mine.team.id}/members", {"user_ids": [str(theirs.product.id)]}),
    ]
    for method, path, body in cases:
        response = await call(api, method, path, body)
        assert response.status_code == 404, f"{method} {path}: {response.text}"

    members = await call(api, "GET", "/members")
    emails = {row["email"] for row in members.json()["members"]}
    assert theirs.product.email not in emails
    teams = await call(api, "GET", "/teams")
    assert {row["id"] for row in teams.json()["teams"]} == {str(mine.team.id)}


async def test_company_endpoint_shows_only_own_company(
    db: AsyncSession, api: AsyncClient, make_company: MakeCompany, make_user: MakeUser
) -> None:
    mine = await _make_fixture(db, make_company, make_user)
    await _make_fixture(db, make_company, make_user)
    await sign_in(api, mine.owner)

    response = await call(api, "GET", "/company")

    assert response.json()["id"] == str(mine.company_id)


# --- приглашения (S2b-2) ----------------------------------------------------------------


async def test_invite_creates_users_and_queues_letters(
    db: AsyncSession, api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.owner)
    emails = [f"a-{uuid.uuid4().hex[-8:]}@example.com", f"b-{uuid.uuid4().hex[-8:]}@example.com"]

    response = await call(
        api,
        "POST",
        "/members/invite",
        {
            "emails": emails,
            "role": "analyst",
            "team_ids": [str(org_fixture.team.id)],
            "locale": "en",
        },
    )

    assert response.status_code == 201
    created = response.json()["members"]
    assert {row["email"] for row in created} == set(emails)
    assert {row["state"] for row in created} == {"invited"}
    for row in created:
        user = await org.require_member(
            db, company_id=org_fixture.company_id, user_id=uuid.UUID(row["id"])
        )
        assert user.status == UserStatus.INVITED
        assert user.locale == Locale.EN
        assert await org_repo.teams_of_user(
            db, company_id=org_fixture.company_id, user_id=user.id
        ) == [org_fixture.team.id]
        notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
        assert notification is not None
        assert notification.kind == NotificationKind.INVITE
        assert notification.payload["inviter_name"] == org_fixture.owner.name


async def test_invite_rejects_known_emails(
    db: AsyncSession, api: AsyncClient, make_company: MakeCompany, make_user: MakeUser
) -> None:
    mine = await _make_fixture(db, make_company, make_user)
    theirs = await _make_fixture(db, make_company, make_user)
    await sign_in(api, mine.owner)

    same = await call(
        api,
        "POST",
        "/members/invite",
        {"emails": [mine.analyst.email], "role": "product", "team_ids": [], "locale": "ru"},
    )
    other = await call(
        api,
        "POST",
        "/members/invite",
        {"emails": [theirs.analyst.email], "role": "product", "team_ids": [], "locale": "ru"},
    )

    assert same.status_code == 409
    assert same.json()["code"] == "email_in_company"
    assert other.status_code == 409
    assert other.json()["code"] == "email_taken"


async def test_resend_replaces_the_old_link(
    db: AsyncSession, api: AsyncClient, org_fixture: Fixture, mailer: MemoryMailer, settings: Any
) -> None:
    await sign_in(api, org_fixture.owner)
    email = f"c-{uuid.uuid4().hex[-8:]}@example.com"
    created = (
        await call(
            api,
            "POST",
            "/members/invite",
            {"emails": [email], "role": "product", "team_ids": [], "locale": "ru"},
        )
    ).json()["members"][0]
    user_id = uuid.UUID(created["id"])
    first = await db.scalar(select(Notification.id).where(Notification.user_id == user_id))
    assert first is not None
    await notify.deliver(db, first, settings=settings)
    old_link = mailer.sent[0].text.split("#token=", 1)[1].split()[0]

    response = await call(api, "POST", f"/members/{user_id}/invite/resend")

    assert response.status_code == 202
    letters = await db.scalars(
        select(Notification.id)
        .where(Notification.user_id == user_id)
        .order_by(Notification.created_at)
    )
    ids = list(letters)
    assert len(ids) == 2
    await notify.deliver(db, ids[1], settings=settings)
    new_link = mailer.sent[1].text.split("#token=", 1)[1].split()[0]
    assert new_link != old_link
    # Старая ссылка умерла вместе с прежним приглашением.
    with pytest.raises(AppError) as failed:
        await auth.invite_info(db, old_link)
    assert failed.value.code in {"link_invalid", "link_expired"}


async def test_revoked_invite_cannot_be_accepted(
    db: AsyncSession, api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.owner)
    email = f"d-{uuid.uuid4().hex[-8:]}@example.com"
    created = (
        await call(
            api,
            "POST",
            "/members/invite",
            {"emails": [email], "role": "product", "team_ids": [], "locale": "ru"},
        )
    ).json()["members"][0]
    user_id = uuid.UUID(created["id"])

    response = await call(api, "POST", f"/members/{user_id}/invite/revoke")

    assert response.status_code == 204
    user = await org.require_member(db, company_id=org_fixture.company_id, user_id=user_id)
    assert user.status == UserStatus.DISABLED
    token = await db.scalar(
        select(EmailToken).where(
            EmailToken.user_id == user_id, EmailToken.purpose == TokenPurpose.INVITE
        )
    )
    assert token is not None
    assert token.revoked_at is not None
    # Повторный отзыв — конфликт: отзывать уже нечего.
    again = await call(api, "POST", f"/members/{user_id}/invite/revoke")
    assert again.status_code == 409
    assert again.json()["code"] == "not_invited"


# --- роли, отключение, последний владелец ---------------------------------------------


async def test_last_owner_cannot_lose_the_role_or_access(
    api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.owner)
    owner = str(org_fixture.owner.id)

    demote = await call(api, "PATCH", f"/members/{owner}", {"role": "analyst"})
    disable = await call(api, "POST", f"/members/{owner}/disable")

    assert demote.status_code == 409
    assert demote.json()["code"] == "last_owner"
    assert disable.status_code == 409


async def test_second_owner_frees_the_first(
    db: AsyncSession, api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.owner)
    assert (
        await call(api, "PATCH", f"/members/{org_fixture.analyst.id}", {"role": "owner"})
    ).status_code == 204

    response = await call(api, "PATCH", f"/members/{org_fixture.owner.id}", {"role": "analyst"})

    assert response.status_code == 204
    await db.refresh(org_fixture.owner)
    assert org_fixture.owner.role == Role.ANALYST


async def test_disabled_member_loses_access_at_once(api: AsyncClient, org_fixture: Fixture) -> None:
    await sign_in(api, org_fixture.product)
    assert (await api.get(f"{API}/auth/me")).status_code == 200
    product_client_cookies = dict(api.cookies)

    await sign_in(api, org_fixture.owner)
    disabled = await call(api, "POST", f"/members/{org_fixture.product.id}/disable")

    assert disabled.status_code == 204
    api.cookies.clear()
    for name, value in product_client_cookies.items():
        api.cookies.set(name, value)
    assert (await api.get(f"{API}/auth/me")).status_code == 401


async def test_product_cannot_approve_and_loses_approval_on_demotion(
    db: AsyncSession, api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.owner)

    forbidden = await call(
        api,
        "PATCH",
        f"/teams/{org_fixture.team.id}",
        {"approver_ids": [str(org_fixture.product.id)]},
    )
    assert forbidden.status_code == 400
    assert forbidden.json()["code"] == "not_approver"

    demoted = await call(api, "PATCH", f"/members/{org_fixture.analyst.id}", {"role": "product"})

    assert demoted.status_code == 204
    left = await db.scalars(
        select(TeamApprover.user_id).where(TeamApprover.user_id == org_fixture.analyst.id)
    )
    assert list(left) == []


# --- команды (S2b-1, S2b-3) -------------------------------------------------------------


async def test_team_name_is_unique_inside_company_only(
    db: AsyncSession, api: AsyncClient, make_company: MakeCompany, make_user: MakeUser
) -> None:
    mine = await _make_fixture(db, make_company, make_user)
    theirs = await _make_fixture(db, make_company, make_user)
    await sign_in(api, mine.owner)

    duplicate = await call(
        api, "POST", "/teams", {"name": "growth", "description": "", "approver_ids": []}
    )

    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "team_name_taken"
    # В другой компании команда с тем же названием уже есть и никому не мешает.
    assert theirs.team.name == mine.team.name


async def test_team_card_shows_members_and_approvers(
    api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.analyst)

    response = await call(api, "GET", f"/teams/{org_fixture.team.id}")

    body = response.json()
    assert body["member_count"] == 2
    approving = {row["email"] for row in body["members"] if row["approves"]}
    assert approving == {org_fixture.analyst.email}


async def test_removing_member_from_team_drops_approval(
    db: AsyncSession, api: AsyncClient, org_fixture: Fixture
) -> None:
    await sign_in(api, org_fixture.owner)

    response = await call(
        api,
        "PUT",
        f"/teams/{org_fixture.team.id}/members",
        {"user_ids": [str(org_fixture.product.id)]},
    )

    assert response.status_code == 204
    members = await db.scalars(
        select(TeamMember.user_id).where(TeamMember.team_id == org_fixture.team.id)
    )
    assert list(members) == [org_fixture.product.id]
    approvers = await db.scalars(
        select(TeamApprover.user_id).where(TeamApprover.team_id == org_fixture.team.id)
    )
    assert list(approvers) == []


async def test_new_team_can_start_without_approvers(api: AsyncClient, org_fixture: Fixture) -> None:
    """S2b-1: одобряющих можно назначить позже — тесты команды просто нельзя отправить."""
    await sign_in(api, org_fixture.owner)

    response = await call(
        api, "POST", "/teams", {"name": "Retention", "description": "Удержание", "approver_ids": []}
    )

    assert response.status_code == 201
    assert response.json()["approver_ids"] == []


# --- контекст компании (A6) ---------------------------------------------------------------


async def test_analyst_edits_company_context(api: AsyncClient, org_fixture: Fixture) -> None:
    await sign_in(api, org_fixture.analyst)

    saved = await call(
        api,
        "PUT",
        "/company/context",
        {"business": "Каршеринг", "data_notes": "События в ClickHouse"},
    )
    read = await call(api, "GET", "/company")

    assert saved.status_code == 200
    filled = {name: text for name, text in read.json()["context"].items() if text}
    assert filled == {"business": "Каршеринг", "data_notes": "События в ClickHouse"}
