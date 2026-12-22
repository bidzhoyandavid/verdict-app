"""Письма: шаблоны RU/EN, выписка токена при отправке, повторы, уборка (этап 1, шаг 3)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany, MakeUser
from verdict.config import Settings
from verdict.modules.auth import service as auth
from verdict.modules.auth.models import AuthSession, EmailToken, LoginAttempt
from verdict.modules.auth.security import token_hash
from verdict.modules.notify import service as notify
from verdict.modules.notify.mailer import Letter, MemoryMailer, build_message
from verdict.modules.notify.models import Notification, NotificationKind, NotificationStatus
from verdict.modules.notify.render import SUBJECTS, render
from verdict.modules.org import service as org
from verdict.modules.org.models import Locale, Role, User, UserStatus

pytestmark = pytest.mark.stage_1


async def _invited_user(
    db: AsyncSession, make_company: MakeCompany, *, locale: Locale = Locale.RU
) -> tuple[User, EmailToken]:
    created = await make_company()
    created.owner.locale = locale
    token = await auth.create_invite(db, created.owner, created_by=None)
    notification = await notify.queue_invite(
        db, user=created.owner, company=created.company, email_token_id=token.id
    )
    await db.commit()
    assert notification.status == NotificationStatus.PENDING
    return created.owner, token


def _link_from(letter: Letter) -> str:
    [line] = [part for part in letter.text.split() if "#token=" in part]
    return line


# --- приглашение ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("locale", "subject_start", "button"),
    [(Locale.RU, "Приглашение в Verdict", "Создать аккаунт"), (Locale.EN, "Invitation", "Create")],
)
async def test_invite_email_is_rendered_in_user_locale(
    db: AsyncSession,
    make_company: MakeCompany,
    mailer: MemoryMailer,
    settings: Settings,
    locale: Locale,
    subject_start: str,
    button: str,
) -> None:
    user, _ = await _invited_user(db, make_company, locale=locale)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None

    status = await notify.deliver(db, notification.id, settings=settings)

    assert status == NotificationStatus.SENT
    [letter] = mailer.sent
    assert letter.to_email == user.email
    assert letter.subject.startswith(subject_start)
    assert button in letter.html
    assert settings.public_url in _link_from(letter)
    await db.refresh(notification)
    assert notification.status == NotificationStatus.SENT
    assert notification.sent_at is not None


async def test_invite_link_from_email_opens_invite(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    user, token = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None

    await notify.deliver(db, notification.id, settings=settings)

    raw = _link_from(mailer.sent[0]).split("#token=", 1)[1]
    # Токен выписан при отправке: в базе — только его хеш.
    await db.refresh(token)
    assert token.token_hash == token_hash(raw)
    info = await auth.invite_info(db, raw)
    assert info.email == user.email


async def test_email_never_stores_raw_token(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    user, _ = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None

    await notify.deliver(db, notification.id, settings=settings)

    raw = _link_from(mailer.sent[0]).split("#token=", 1)[1]
    await db.refresh(notification)
    # В строке письма — только хеш ссылки (в email_token) и данные для шаблона.
    assert raw not in str(notification.payload)
    assert raw not in notification.to_email


async def test_used_link_is_not_sent(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    """Приглашение приняли до отправки письма — письмо уже не нужно."""
    user, token = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None
    token.used_at = datetime.now(UTC)
    await db.commit()

    status = await notify.deliver(db, notification.id, settings=settings)

    assert status == NotificationStatus.SKIPPED
    assert mailer.sent == []


async def test_deliver_twice_sends_one_email(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    user, _ = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None

    await notify.deliver(db, notification.id, settings=settings)
    again = await notify.deliver(db, notification.id, settings=settings)

    assert again == NotificationStatus.SENT
    assert len(mailer.sent) == 1


async def test_unknown_notification_is_skipped(db: AsyncSession, settings: Settings) -> None:
    assert await notify.deliver(db, uuid.uuid4(), settings=settings) == NotificationStatus.SKIPPED


# --- ошибки почты ---------------------------------------------------------------------


async def test_smtp_failure_keeps_letter_pending(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    """Почта упала — строка остаётся pending, исключение уходит в procrastinate."""
    user, _ = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None
    mailer.fail_with = "relay down"

    with pytest.raises(Exception, match="relay down"):
        await notify.deliver(db, notification.id, settings=settings)

    await db.refresh(notification)
    assert notification.status == NotificationStatus.PENDING
    assert notification.attempts == 1
    assert "relay down" in notification.last_error

    mailer.fail_with = None
    assert await notify.deliver(db, notification.id, settings=settings) == NotificationStatus.SENT
    await db.refresh(notification)
    assert notification.last_error == ""


async def test_letter_fails_after_last_attempt(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    user, _ = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None
    notification.attempts = notify.MAX_ATTEMPTS - 1
    await db.commit()
    mailer.fail_with = "relay down"

    with pytest.raises(Exception, match="relay down"):
        await notify.deliver(db, notification.id, settings=settings)

    await db.refresh(notification)
    assert notification.status == NotificationStatus.FAILED


# --- сброс пароля ----------------------------------------------------------------------


async def test_password_reset_email_has_one_time_link(
    db: AsyncSession, make_user: MakeUser, mailer: MemoryMailer, settings: Settings
) -> None:
    user = await make_user(locale=Locale.EN)
    token_id = await auth.request_password_reset(db, user.email)
    assert token_id is not None
    notification = await notify.queue_password_reset(db, email_token_id=token_id)
    assert notification is not None
    await db.commit()

    await notify.deliver(db, notification.id, settings=settings)

    [letter] = mailer.sent
    assert letter.subject == SUBJECTS[NotificationKind.PASSWORD_RESET]["en"]
    assert str(settings.reset_ttl_minutes) in letter.text
    raw = _link_from(letter).split("#token=", 1)[1]
    signed = await auth.reset_password(db, raw, password="brand new words 7", settings=settings)
    assert signed.user.id == user.id


async def test_forgot_password_queues_letter(
    db: AsyncSession, api: AsyncClient, make_user: MakeUser
) -> None:
    """Эндпоинт создаёт письмо; отправляет его воркер."""
    user = await make_user()

    response = await api.post("/api/v1/auth/password/forgot", json={"email": user.email})

    assert response.status_code == 202
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None
    assert notification.kind == NotificationKind.PASSWORD_RESET
    assert notification.status == NotificationStatus.PENDING
    assert notification.email_token_id is not None


async def test_forgot_password_for_unknown_email_queues_nothing(
    db: AsyncSession, api: AsyncClient
) -> None:
    response = await api.post("/api/v1/auth/password/forgot", json={"email": "nobody@example.com"})

    assert response.status_code == 202
    assert await db.scalar(select(Notification.id).limit(1)) is None


# --- «присоединился» ---------------------------------------------------------------------


async def test_member_joined_goes_to_inviter(
    db: AsyncSession, make_company: MakeCompany, mailer: MemoryMailer, settings: Settings
) -> None:
    created = await make_company()
    owner = created.owner
    org.activate_user(db, owner, name="Борис", locale=Locale.RU)
    member = User(
        company_id=created.company.id,
        email=f"anna-{uuid.uuid4().hex[-8:]}@example.com",
        name="Анна",
        role=Role.ANALYST,
        status=UserStatus.ACTIVE,
    )
    db.add(member)
    await db.flush()

    notification = await notify.queue_member_joined(
        db, member=member, company=created.company, inviter_id=owner.id
    )
    assert notification is not None
    await db.commit()
    await notify.deliver(db, notification.id, settings=settings)

    [letter] = mailer.sent
    assert letter.to_email == owner.email
    assert "Анна" in letter.subject
    assert member.email in letter.text
    # Ссылки с токеном в этом письме нет — только адрес экрана участников.
    assert "#token=" not in letter.text
    assert f"{settings.public_url}/settings/members" in letter.text


async def test_member_joined_without_inviter_is_not_queued(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    assert (
        await notify.queue_member_joined(
            db, member=created.owner, company=created.company, inviter_id=created.owner.id
        )
        is None
    )


# --- изоляция компаний --------------------------------------------------------------------


async def test_notification_cannot_point_to_user_of_other_company(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    a = await make_company()
    b = await make_company()
    db.add(
        Notification(
            company_id=a.company.id,
            user_id=b.owner.id,
            to_email=b.owner.email,
            kind=NotificationKind.INVITE,
            locale=Locale.RU,
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()


# --- добор и уборка -----------------------------------------------------------------------


async def test_sweep_picks_up_forgotten_letters(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    user, _ = await _invited_user(db, make_company)
    notification = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert notification is not None

    assert notification.id not in await notify.pending_to_resend(db)

    await db.execute(
        update(Notification)
        .where(Notification.id == notification.id)
        .values(created_at=datetime.now(UTC) - notify.STALE_AFTER - timedelta(minutes=1))
    )
    assert notification.id in await notify.pending_to_resend(db)


async def test_purge_removes_old_attempts_and_expired_sessions(
    db: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    now = datetime.now(UTC)
    db.add_all(
        [
            LoginAttempt(email=user.email, succeeded=False),
            AuthSession(
                token_hash=token_hash("stale"),
                user_id=user.id,
                company_id=user.company_id,
                last_seen_at=now - timedelta(days=30),
                expires_at=now - timedelta(days=1),
            ),
            AuthSession(
                token_hash=token_hash("alive"),
                user_id=user.id,
                company_id=user.company_id,
                last_seen_at=now,
                expires_at=now + timedelta(days=1),
            ),
        ]
    )
    await db.flush()
    await db.execute(
        update(LoginAttempt)
        .where(LoginAttempt.email == user.email)
        .values(created_at=now - timedelta(days=2))
    )

    attempts, sessions = await auth.purge_stale(db)

    assert attempts == 1
    assert sessions == 1
    assert await db.scalar(select(AuthSession.token_hash)) == token_hash("alive")


# --- шаблоны ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(NotificationKind))
@pytest.mark.parametrize("locale", [Locale.RU, Locale.EN])
def test_every_template_renders_in_both_languages(kind: NotificationKind, locale: Locale) -> None:
    letter = render(
        kind,
        locale.value,
        {
            "user_name": "Анна",
            "company_name": "Acme",
            "inviter_name": "Борис",
            "role_name": "аналитик",
            "team_names": ["Growth"],
            "member_name": "Анна",
            "member_email": "anna@example.com",
            "link": "http://localhost:5180/invite#token=x",
            "expires_days": 7,
            "expires_minutes": 60,
            "test_name": "Зелёная кнопка",
            "actor_name": "Борис",
            "comment": "Посмотрите базовое значение",
            "fields": ["Аудитория"],
            "changes": [{"name": "Аудитория", "before": "—", "after": "Новые"}],
            "working_days": 2,
            "reason": "Мало данных",
            "planned_stop": "01.02.2026",
            "stop_reason": "сбой или вред",
            "details": "Упала оплата",
            "decision": "extend",
            "deviations": 2,
            "metric_name": "Конверсия в заказ",
        },
        to_email="anna@example.com",
        to_name="Анна",
    )
    assert letter.subject
    assert letter.text.strip()
    assert "<html" in letter.html
    # Шаблон не должен оставлять незаполненных мест.
    assert "{{" not in letter.html + letter.text


def test_message_carries_text_and_html_parts() -> None:
    message = build_message(
        Letter(
            to_email="anna@example.com",
            to_name="Анна",
            subject="Тема",
            text="текст",
            html="<p>текст</p>",
        ),
        "Verdict <no-reply@verdict.local>",
    )

    assert message["Subject"] == "Тема"
    assert {part.get_content_type() for part in message.walk()} >= {
        "text/plain",
        "text/html",
    }
