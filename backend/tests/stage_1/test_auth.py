"""17.3: вход, сессии, CSRF, блокировка, пароли, приглашения (A1–A3, S1, S1b, tech-spec 7)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import PASSWORD, MakeCompany, MakeUser, csrf
from verdict import admin
from verdict.config import Settings
from verdict.modules.audit.models import AuditLog
from verdict.modules.auth import service as auth
from verdict.modules.auth.deps import CSRF_COOKIE, SESSION_COOKIE
from verdict.modules.auth.models import AuthSession, Credential, EmailToken, TokenPurpose
from verdict.modules.auth.security import (
    csrf_matches,
    csrf_token,
    password_is_strong,
    token_hash,
    verify_password,
)
from verdict.modules.org import service as org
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

pytestmark = pytest.mark.stage_1

NEW_PASSWORD = "another test phrase 7"


async def login(api: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await api.post("/api/v1/auth/login", json={"email": email, "password": password})


async def session_count(db: AsyncSession, user: User) -> int:
    stmt = select(func.count()).select_from(AuthSession).where(AuthSession.user_id == user.id)
    return int(await db.scalar(stmt) or 0)


# --- правила и примитивы --------------------------------------------------------------


@pytest.mark.parametrize(
    ("password", "ok"),
    [
        ("short1", False),
        ("onlyletterslong", False),
        ("1234567890", False),
        ("letters and 1", True),
        ("пароль-на-русском-1", True),
        ("x1" * 129, False),
    ],
)
def test_password_rule(password: str, ok: bool) -> None:
    assert password_is_strong(password) is ok


def test_csrf_token_bound_to_session_and_key() -> None:
    value = csrf_token("key", "session-a")
    assert csrf_matches("key", "session-a", value)
    assert not csrf_matches("key", "session-b", value)
    assert not csrf_matches("other-key", "session-a", value)
    assert not csrf_matches("key", "session-a", "")


async def test_missing_hash_never_verifies() -> None:
    assert not (await verify_password(None, "anything 1")).ok


# --- вход ------------------------------------------------------------------------------


async def test_login_sets_cookies_and_returns_me(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user(email="anna@acme.com")

    response = await login(api, "  ANNA@acme.com ")

    assert response.status_code == 200, response.text
    me = response.json()
    assert me["email"] == "anna@acme.com"
    assert me["role"] == "owner"
    assert me["company"]["id"] == str(user.company_id)
    assert "members.manage" in me["permissions"]

    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith(f"{SESSION_COOKIE}="))
    csrf_cookie = next(c for c in cookies if c.startswith(f"{CSRF_COOKIE}="))
    assert "HttpOnly" in session_cookie
    assert "SameSite=lax" in session_cookie
    assert "HttpOnly" not in csrf_cookie

    actions = await db.scalars(select(AuditLog.action).where(AuditLog.actor_id == user.id))
    assert "auth.login" in list(actions)


async def test_secrets_are_not_stored_raw(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    await login(api, user.email)
    raw = api.cookies.get(SESSION_COOKIE)
    assert raw

    stored = await db.scalar(select(Credential.password_hash).where(Credential.user_id == user.id))
    assert stored is not None
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored
    hashes = list(await db.scalars(select(AuthSession.token_hash)))
    assert token_hash(raw) in hashes
    assert raw.encode() not in hashes


async def test_wrong_password_unknown_email_and_invited_look_the_same(
    api: AsyncClient, make_user: MakeUser, make_company: MakeCompany
) -> None:
    user = await make_user()
    invited = (await make_company()).owner

    responses = [
        await login(api, user.email, "wrong password 1"),
        await login(api, "nobody@example.com"),
        await login(api, invited.email),
    ]

    assert {r.status_code for r in responses} == {401}
    assert {r.json()["code"] for r in responses} == {"invalid_credentials"}
    assert len({r.json()["message"] for r in responses}) == 1


async def test_five_failures_lock_the_email(api: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user()
    other = await make_user()
    for _ in range(5):
        assert (await login(api, user.email, "wrong password 1")).status_code == 401

    locked = await login(api, user.email)

    assert locked.status_code == 429
    assert locked.json()["code"] == "login_locked"
    # Блокировка по почте, а не по клиенту: соседний пользователь входит.
    assert (await login(api, other.email)).status_code == 200


async def test_unknown_email_locks_too(api: AsyncClient) -> None:
    # Иначе по блокировке можно было бы понять, какие адреса зарегистрированы.
    for _ in range(5):
        await login(api, "ghost@example.com")
    assert (await login(api, "ghost@example.com")).json()["code"] == "login_locked"


async def test_success_resets_failure_count(api: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user()
    for _ in range(4):
        await login(api, user.email, "wrong password 1")
    assert (await login(api, user.email)).status_code == 200
    for _ in range(4):
        await login(api, user.email, "wrong password 1")

    assert (await login(api, user.email)).status_code == 200


async def test_disabled_company_cannot_log_in_and_sessions_stop(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    assert (await login(api, user.email)).status_code == 200
    company = await org.get_company(db, user.company_id)
    assert company is not None

    await org.set_company_status(db, name=company.name, status=CompanyStatus.DISABLED)
    await db.commit()

    me = await api.get("/api/v1/auth/me")
    assert me.status_code == 403
    assert me.json()["code"] == "company_disabled"
    relogin = await login(api, user.email)
    assert relogin.status_code == 403
    assert relogin.json()["code"] == "company_disabled"
    # Неверный пароль у отключённой компании — та же общая ошибка: статус не выдаётся.
    assert (await login(api, user.email, "wrong password 1")).json()["code"] == (
        "invalid_credentials"
    )


async def test_disabled_user_session_dies(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    await login(api, user.email)

    await db.execute(update(User).where(User.id == user.id).values(status=UserStatus.DISABLED))
    await db.commit()

    assert (await api.get("/api/v1/auth/me")).status_code == 401
    assert await session_count(db, user) == 0


# --- сессия и CSRF ---------------------------------------------------------------------


async def test_me_requires_session(api: AsyncClient) -> None:
    response = await api.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_forged_cookie_rejected(api: AsyncClient) -> None:
    api.cookies.set(SESSION_COOKIE, "made-up-token")
    assert (await api.get("/api/v1/auth/me")).status_code == 401


async def test_errors_speak_user_language(api: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user(locale=Locale.EN)
    await login(api, user.email)

    response = await api.patch(
        "/api/v1/auth/me", json={"name": " "}, headers={**csrf(api), "accept-language": "ru"}
    )

    assert response.json()["message"] == "Please enter your name."


@pytest.mark.parametrize("header", [None, "", "0" * 64])
async def test_changes_require_csrf(
    api: AsyncClient, make_user: MakeUser, header: str | None
) -> None:
    user = await make_user()
    await login(api, user.email)
    headers = {} if header is None else {"x-csrf-token": header}

    response = await api.patch("/api/v1/auth/me", json={"name": "Hacker"}, headers=headers)

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"


async def test_csrf_of_another_session_rejected(
    app: object, api: AsyncClient, make_user: MakeUser
) -> None:
    first, second = await make_user(), await make_user()
    await login(api, first.email)
    foreign = csrf(api)
    api.cookies.clear()
    await login(api, second.email)

    response = await api.patch("/api/v1/auth/me", json={"name": "X"}, headers=foreign)

    assert response.json()["code"] == "csrf_failed"


async def test_update_profile(api: AsyncClient, db: AsyncSession, make_user: MakeUser) -> None:
    user = await make_user()
    await login(api, user.email)

    response = await api.patch(
        "/api/v1/auth/me", json={"name": " Анна ", "locale": "en"}, headers=csrf(api)
    )

    assert response.status_code == 200, response.text
    assert (response.json()["name"], response.json()["locale"]) == ("Анна", "en")
    await db.refresh(user)
    assert (user.name, user.locale) == ("Анна", "en")


async def test_expired_session_rejected_and_removed(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    await login(api, user.email)
    await db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user.id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()

    assert (await api.get("/api/v1/auth/me")).status_code == 401
    assert await session_count(db, user) == 0


async def test_active_session_is_extended(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser, settings: Settings
) -> None:
    user = await make_user()
    await login(api, user.email)
    stale = datetime.now(UTC) - timedelta(hours=2)
    await db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user.id)
        .values(last_seen_at=stale, expires_at=stale + timedelta(days=1))
    )
    await db.commit()

    response = await api.get("/api/v1/auth/me")

    assert response.status_code == 200
    assert any(c.startswith(f"{SESSION_COOKIE}=") for c in response.headers.get_list("set-cookie"))
    expires = await db.scalar(select(AuthSession.expires_at).where(AuthSession.user_id == user.id))
    assert expires is not None
    assert expires > datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours - 1)


async def test_logout_ends_only_this_session(
    app: object, api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    await login(api, user.email)
    other_device = dict(api.cookies)
    api.cookies.clear()
    await login(api, user.email)

    response = await api.post("/api/v1/auth/logout", headers=csrf(api))

    assert response.status_code == 204
    assert (await api.get("/api/v1/auth/me")).status_code == 401
    api.cookies.clear()
    api.cookies.update(other_device)
    assert (await api.get("/api/v1/auth/me")).status_code == 200


async def test_logout_everywhere(api: AsyncClient, db: AsyncSession, make_user: MakeUser) -> None:
    user = await make_user()
    await login(api, user.email)
    await login(api, user.email)
    assert await session_count(db, user) == 2

    assert (await api.post("/api/v1/auth/logout-all", headers=csrf(api))).status_code == 204

    assert await session_count(db, user) == 0


async def test_session_sees_only_own_company(api: AsyncClient, make_user: MakeUser) -> None:
    mine, theirs = await make_user(), await make_user()
    await login(api, mine.email)

    me = (await api.get("/api/v1/auth/me")).json()

    assert me["company"]["id"] == str(mine.company_id) != str(theirs.company_id)


@pytest.mark.parametrize(
    ("role", "manage_members"),
    [(Role.OWNER, True), (Role.ANALYST, False), (Role.PRODUCT, False)],
)
async def test_me_permissions_follow_role(
    api: AsyncClient, make_user: MakeUser, role: Role, manage_members: bool
) -> None:
    owner = await make_user()
    member = await make_user(company_id=owner.company_id, role=role)
    await login(api, member.email)

    permissions = (await api.get("/api/v1/auth/me")).json()["permissions"]

    assert ("members.manage" in permissions) is manage_members


# --- смена и сброс пароля -------------------------------------------------------------


async def test_change_password_closes_other_sessions(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    await login(api, user.email)
    await login(api, user.email)
    assert await session_count(db, user) == 2

    response = await api.post(
        "/api/v1/auth/password/change",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=csrf(api),
    )

    assert response.status_code == 204, response.text
    assert await session_count(db, user) == 1
    assert (await api.get("/api/v1/auth/me")).status_code == 200
    api.cookies.clear()
    assert (await login(api, user.email)).status_code == 401
    assert (await login(api, user.email, NEW_PASSWORD)).status_code == 200


@pytest.mark.parametrize(
    ("current", "new", "code"),
    [
        ("wrong password 1", NEW_PASSWORD, "wrong_current_password"),
        (PASSWORD, "short", "weak_password"),
    ],
)
async def test_change_password_errors(
    api: AsyncClient, make_user: MakeUser, current: str, new: str, code: str
) -> None:
    user = await make_user()
    await login(api, user.email)

    response = await api.post(
        "/api/v1/auth/password/change",
        json={"current_password": current, "new_password": new},
        headers=csrf(api),
    )

    assert response.status_code == 400
    assert response.json()["code"] == code


async def reset_tokens(db: AsyncSession, user: User) -> list[EmailToken]:
    stmt = select(EmailToken).where(
        EmailToken.user_id == user.id, EmailToken.purpose == TokenPurpose.RESET
    )
    return list(await db.scalars(stmt))


async def test_forgot_password_same_answer_for_everyone(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()

    known = await api.post("/api/v1/auth/password/forgot", json={"email": user.email.upper()})
    unknown = await api.post("/api/v1/auth/password/forgot", json={"email": "who@example.com"})
    again = await api.post("/api/v1/auth/password/forgot", json={"email": user.email})

    assert known.status_code == unknown.status_code == again.status_code == 202
    assert known.content == unknown.content
    # Повтор в ту же минуту письма не создаёт.
    assert len(await reset_tokens(db, user)) == 1


async def test_reset_password_flow(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser, settings: Settings
) -> None:
    user = await make_user()
    await login(api, user.email)
    for _ in range(3):
        await login(api, user.email, "wrong password 1")
    token_id = await auth.request_password_reset(db, user.email)
    assert token_id is not None
    raw = await auth.issue_token(db, token_id, settings)
    assert raw is not None
    await db.commit()
    api.cookies.clear()

    response = await api.post(
        "/api/v1/auth/password/reset", json={"token": raw, "password": NEW_PASSWORD}
    )

    assert response.status_code == 200, response.text
    assert response.json()["email"] == user.email
    # Старые сессии закрыты, новая открыта.
    assert await session_count(db, user) == 1
    assert (await api.get("/api/v1/auth/me")).status_code == 200
    reused = await api.post(
        "/api/v1/auth/password/reset", json={"token": raw, "password": NEW_PASSWORD}
    )
    assert reused.status_code == 409
    assert reused.json()["code"] == "link_used"
    assert (await login(api, user.email, NEW_PASSWORD)).status_code == 200


async def test_reset_link_expires(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser, settings: Settings
) -> None:
    user = await make_user()
    token_id = await auth.request_password_reset(db, user.email)
    assert token_id is not None
    raw = await auth.issue_token(db, token_id, settings)
    await db.execute(
        update(EmailToken)
        .where(EmailToken.id == token_id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()

    response = await api.post(
        "/api/v1/auth/password/reset", json={"token": raw, "password": NEW_PASSWORD}
    )

    assert response.status_code == 410
    assert response.json()["code"] == "reset_link_expired"


@pytest.mark.parametrize("token", ["garbage", "x" * 43])
async def test_unknown_link_invalid(api: AsyncClient, token: str) -> None:
    for path, body in [
        ("/api/v1/auth/password/reset", {"token": token, "password": NEW_PASSWORD}),
        ("/api/v1/auth/invite/lookup", {"token": token}),
    ]:
        response = await api.post(path, json=body)
        assert response.status_code == 404
        assert response.json()["code"] == "link_invalid"


# --- приглашения ----------------------------------------------------------------------


async def invite_link(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> tuple[User, str]:
    """Компания через команду администратора и ссылка, которую воркер положит в письмо."""
    await admin.create_company(
        sessions,
        name="Invite Co",
        owner_email="owner@invite.example.com",
        owner_name="Анна",
        locale=Locale.RU,
    )
    owner = await org.user_by_email(db, "owner@invite.example.com")
    assert owner is not None
    token_id = await db.scalar(select(EmailToken.id).where(EmailToken.user_id == owner.id))
    assert token_id is not None
    raw = await auth.issue_token(db, token_id, settings)
    assert raw is not None
    await db.commit()
    return owner, raw


async def test_admin_creates_invite_without_raw_token(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await admin.create_company(
        sessions, name="Raw Co", owner_email="o@raw.example.com", owner_name="O", locale=Locale.RU
    )
    owner = await org.user_by_email(db, "o@raw.example.com")
    assert owner is not None
    [invite] = await db.scalars(select(EmailToken).where(EmailToken.user_id == owner.id))

    assert invite.purpose == TokenPurpose.INVITE
    # Токен выпишет воркер при отправке — до этого ссылки нет.
    assert invite.token_hash is None
    assert invite.expires_at is None


async def test_invite_lookup_and_accept(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    owner, raw = await invite_link(db, sessions, settings)
    team = Team(company_id=owner.company_id, name="Growth")
    db.add(team)
    await db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner.id, company_id=owner.company_id))
    await db.commit()

    info = await api.post("/api/v1/auth/invite/lookup", json={"token": raw})
    assert info.status_code == 200, info.text
    assert info.json() | {"expires_at": None} == {
        "email": "owner@invite.example.com",
        "name": "Анна",
        "role": "owner",
        "locale": "ru",
        "company_name": "Invite Co",
        "inviter_name": None,
        "team_names": ["Growth"],
        "expires_at": None,
    }

    accepted = await api.post(
        "/api/v1/auth/invite/accept",
        json={"token": raw, "name": "Анна Петрова", "password": PASSWORD, "locale": "en"},
    )

    assert accepted.status_code == 200, accepted.text
    assert (await api.get("/api/v1/auth/me")).json()["name"] == "Анна Петрова"
    await db.refresh(owner)
    assert owner.status == UserStatus.ACTIVE
    assert owner.locale == Locale.EN
    assert owner.email_verified_at is not None
    actions = await db.scalars(select(AuditLog.action).where(AuditLog.object_id == owner.id))
    assert "user.joined" in list(actions)

    for path, body in [
        ("/api/v1/auth/invite/lookup", {"token": raw}),
        (
            "/api/v1/auth/invite/accept",
            {"token": raw, "name": "X", "password": PASSWORD, "locale": "ru"},
        ),
    ]:
        again = await api.post(path, json=body)
        assert again.status_code == 409
        assert again.json()["code"] == "link_used"


async def test_resend_invalidates_previous_link(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    owner, first = await invite_link(db, sessions, settings)
    token_id = await db.scalar(select(EmailToken.id).where(EmailToken.user_id == owner.id))
    assert token_id is not None
    second = await auth.issue_token(db, token_id, settings)
    await db.commit()

    old = await api.post("/api/v1/auth/invite/lookup", json={"token": first})
    new = await api.post("/api/v1/auth/invite/lookup", json={"token": second})

    assert old.status_code == 404
    assert new.status_code == 200


async def test_new_invite_revokes_old_one(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    owner, raw = await invite_link(db, sessions, settings)
    await auth.create_invite(db, owner, created_by=None)
    await db.commit()

    response = await api.post("/api/v1/auth/invite/lookup", json={"token": raw})

    assert response.status_code == 410
    assert response.json()["code"] == "link_expired"


async def test_expired_invite(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    owner, raw = await invite_link(db, sessions, settings)
    await db.execute(
        update(EmailToken)
        .where(EmailToken.user_id == owner.id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()

    response = await api.post("/api/v1/auth/invite/lookup", json={"token": raw})

    assert response.status_code == 410
    assert "отправить приглашение повторно" in response.json()["message"]


async def test_invite_lasts_configured_days(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    owner, _ = await invite_link(db, sessions, settings)
    invite = await db.scalar(select(EmailToken).where(EmailToken.user_id == owner.id))
    assert invite is not None
    assert invite.issued_at is not None
    assert invite.expires_at == invite.issued_at + timedelta(days=settings.invite_ttl_days)


@pytest.mark.parametrize(
    ("name", "password", "code"),
    [(" ", PASSWORD, "name_required"), ("Анна", "short", "weak_password")],
)
async def test_accept_validates_input(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    name: str,
    password: str,
    code: str,
) -> None:
    owner, raw = await invite_link(db, sessions, settings)

    response = await api.post(
        "/api/v1/auth/invite/accept",
        json={"token": raw, "name": name, "password": password, "locale": "ru"},
    )

    assert response.status_code == 400
    assert response.json()["code"] == code
    await db.refresh(owner)
    assert owner.status == UserStatus.INVITED


async def test_invite_of_disabled_company(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    _, raw = await invite_link(db, sessions, settings)
    await db.execute(
        update(Company).where(Company.name == "Invite Co").values(status=CompanyStatus.DISABLED)
    )
    await db.commit()

    response = await api.post("/api/v1/auth/invite/lookup", json={"token": raw})

    assert response.json()["code"] == "company_disabled"


async def test_invite_only_for_invited_user(db: AsyncSession, make_user: MakeUser) -> None:
    user = await make_user()
    with pytest.raises(Exception, match="conflict"):
        await auth.create_invite(db, user, created_by=None)
