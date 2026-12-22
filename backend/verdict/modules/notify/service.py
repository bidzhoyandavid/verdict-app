"""Письма: постановка в очередь и отправка (ТЗ A7, N3, S15; tech-spec 3.2).

Разделение на два шага намеренное. Api (или CLI) только создаёт строку
`notification` в своей транзакции и ставит задачу; письмо собирает и отправляет
воркер: наружу api не ходит (tech-spec 3.1).

Токен для ссылки воркер выписывает перед самой отправкой (`auth.issue_token`):
в базе и в очереди задач сырого токена нет.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings, get_settings
from verdict.modules.auth import service as auth
from verdict.modules.notify import repo
from verdict.modules.notify.mailer import Letter, Mailer, MailerError, get_mailer
from verdict.modules.notify.models import Notification, NotificationKind, NotificationStatus
from verdict.modules.notify.render import (
    day,
    describe_changes,
    field_name,
    normalize_locale,
    render,
    role_name,
    stop_reason,
)
from verdict.modules.org import service as org
from verdict.modules.org.models import Company, User, UserStatus
from verdict.modules.org.permissions import Permission

log = structlog.get_logger(__name__)

# Адреса экранов фронта. Токен — во фрагменте (#): его не видят ни журналы
# прокси, ни заголовок Referer на внешние адреса.
INVITE_PATH = "/invite"
RESET_PATH = "/reset-password"
MEMBERS_PATH = "/settings/members"
TEST_PATH = "/tests/{test_id}"
METRIC_PATH = "/settings/metrics?metric={metric_id}"

# Письма, которые ждут отправки дольше этого, воркер добирает сам: между commit
# и постановкой задачи api мог упасть.
STALE_AFTER = timedelta(minutes=2)
STALE_BATCH = 100
# Ключ в `session.info`: письма, записанные, но ещё не поставленные в очередь.
QUEUED = "queued_letters"
# Столько раз письмо пробуют отправить; дальше — failed и разбор по журналу.
MAX_ATTEMPTS = 5


def _link(settings: Settings, path: str, token: str | None = None) -> str:
    base = settings.public_url.rstrip("/") + path
    return f"{base}#token={token}" if token else base


def _add(
    session: AsyncSession,
    *,
    user: User,
    company_id: uuid.UUID,
    kind: NotificationKind,
    payload: dict[str, Any],
    email_token_id: uuid.UUID | None = None,
) -> Notification:
    notification = Notification(
        company_id=company_id,
        user_id=user.id,
        to_email=user.email,
        kind=kind,
        locale=normalize_locale(user.locale),
        email_token_id=email_token_id,
        # Имя получателя — в payload: в письме обращение должно остаться таким,
        # каким было при отправке.
        payload={"user_name": user.name, **payload},
    )
    session.add(notification)
    return notification


# --- постановка в очередь -------------------------------------------------------------


async def queue_invite(
    session: AsyncSession,
    *,
    user: User,
    company: Company,
    email_token_id: uuid.UUID,
    inviter: User | None = None,
) -> Notification:
    """Письмо-приглашение (S1b). Commit и `deliver_later` — за вызывающим."""
    notification = _add(
        session,
        user=user,
        company_id=company.id,
        kind=NotificationKind.INVITE,
        email_token_id=email_token_id,
        payload={
            "company_name": company.name,
            "inviter_name": inviter.name if inviter else None,
            "role": user.role,
            "team_names": await org.team_names(session, company_id=company.id, user_id=user.id),
        },
    )
    await session.flush()
    return notification


async def queue_password_reset(
    session: AsyncSession, *, email_token_id: uuid.UUID
) -> Notification | None:
    """Письмо сброса пароля (S1). Получателя берём из самой ссылки."""
    found = await auth.email_token_recipient(session, email_token_id)
    if found is None:
        return None
    user, company = found
    notification = _add(
        session,
        user=user,
        company_id=company.id,
        kind=NotificationKind.PASSWORD_RESET,
        email_token_id=email_token_id,
        payload={"company_name": company.name},
    )
    await session.flush()
    return notification


async def queue_member_joined(
    session: AsyncSession, *, member: User, company: Company, inviter_id: uuid.UUID
) -> Notification | None:
    """«Анна присоединилась» — пригласившему (S1b). None, если его уже нет."""
    inviter = await org.get_user(session, company_id=company.id, user_id=inviter_id)
    if inviter is None or inviter.id == member.id:
        return None
    notification = _add(
        session,
        user=inviter,
        company_id=company.id,
        kind=NotificationKind.MEMBER_JOINED,
        payload={
            "company_name": company.name,
            "member_name": member.name,
            "member_email": member.email,
            "role": member.role,
        },
    )
    await session.flush()
    return notification


async def queue_test_event(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    user_id: uuid.UUID,
    test_id: uuid.UUID,
    kind: NotificationKind,
    payload: dict[str, Any],
) -> Notification | None:
    """Письмо о тесте (S15). None, если получателя нет или он не работает в Verdict.

    Отправить — `deliver_queued` после commit: событие рождается в глубине
    сервиса, и передавать письма наверх через каждый ответ было бы легко забыть.
    """
    user = await org.get_user(session, company_id=company_id, user_id=user_id)
    if user is None or user.status != UserStatus.ACTIVE:
        return None
    notification = _add(
        session,
        user=user,
        company_id=company_id,
        kind=kind,
        payload={"test_id": str(test_id), **payload},
    )
    await session.flush()
    session.info.setdefault(QUEUED, []).append(notification)
    return notification


async def queue_metric_check(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    metric_id: uuid.UUID,
    metric_name: str,
    reason: str,
) -> list[Notification]:
    """«Метрике нужна проверка» (S15) — аналитикам компании, кроме того, кто её вызвал.

    `reason`: `new_sql` — новая версия SQL пришла непроверенной (15.2);
    `proposed` — метрику предложил продакт (раздел 16). Метрики общие для
    компании, поэтому пишем всем аналитикам, а не команде.
    """
    actor = (
        await org.get_user(session, company_id=company_id, user_id=actor_id) if actor_id else None
    )
    found: list[Notification] = []
    for user_id in await org.active_user_ids_with(
        session, company_id, Permission.VERIFY_CATALOG_SQL
    ):
        if user_id == actor_id:
            continue
        user = await org.get_user(session, company_id=company_id, user_id=user_id)
        if user is None:
            continue
        found.append(
            _add(
                session,
                user=user,
                company_id=company_id,
                kind=NotificationKind.METRIC_CHECK_NEEDED,
                payload={
                    "metric_id": str(metric_id),
                    "metric_name": metric_name,
                    "reason": reason,
                    "actor_name": actor.name if actor else "",
                },
            )
        )
    await session.flush()
    session.info.setdefault(QUEUED, []).extend(found)
    return found


async def deliver_queued(session: AsyncSession) -> int:
    """Поставить в очередь письма, записанные в этой сессии. Только после commit."""
    queued: list[Notification] = session.info.pop(QUEUED, [])
    # После отката строк в базе нет, и объекты выпали из сессии: слать нечего.
    saved = [item for item in queued if item in session]
    for notification in saved:
        await deliver_later(notification)
    return len(saved)


async def deliver_later(notification: Notification | None) -> None:
    """Поставить отправку в очередь. Только после commit: иначе воркер не найдёт строку.

    Если между commit и этим вызовом процесс упадёт, письмо не потеряется —
    периодическая задача `notify.sweep` доберёт его через STALE_AFTER.
    """
    if notification is None:
        return
    # Импорт здесь: tasks импортирует service, иначе круг.
    from verdict.modules.notify.tasks import send_notification

    await send_notification.defer_async(notification_id=str(notification.id))


# --- отправка (воркер) ------------------------------------------------------------------


def build_letter(notification: Notification, settings: Settings, token: str | None) -> Letter:
    """Собрать письмо из шаблона. Отдельная функция — её проверяют тесты шаблонов."""
    kind = NotificationKind(notification.kind)
    locale = normalize_locale(notification.locale)
    payload = dict(notification.payload)
    recipient_name = str(payload.pop("user_name", "") or "")
    context: dict[str, Any] = {
        "user_name": recipient_name,
        "expires_days": settings.invite_ttl_days,
        "expires_minutes": settings.reset_ttl_minutes,
        **payload,
    }
    if "role" in context:
        context["role_name"] = role_name(str(context["role"]), locale)
    if kind is NotificationKind.INVITE:
        context["link"] = _link(settings, INVITE_PATH, token)
    elif kind is NotificationKind.PASSWORD_RESET:
        context["link"] = _link(settings, RESET_PATH, token)
    elif kind is NotificationKind.MEMBER_JOINED:
        context["link"] = _link(settings, MEMBERS_PATH)
    elif kind is NotificationKind.METRIC_CHECK_NEEDED:
        context["link"] = _link(settings, METRIC_PATH.format(metric_id=context["metric_id"]))
    else:
        # Адрес один на все события: что показать — план, проверку или задачу на
        # разработку — экран теста решает по статусу на момент открытия.
        context["link"] = _link(settings, TEST_PATH.format(test_id=context["test_id"]))
        context["changes"] = describe_changes(payload.get("changes") or [], locale)
        context["fields"] = [field_name(name, locale) for name in payload.get("fields") or []]
        if "planned_stop" in payload:
            context["planned_stop"] = day(payload["planned_stop"], locale)
        if "stop_reason" in payload:
            context["stop_reason"] = stop_reason(str(payload["stop_reason"]), locale)
    return render(
        kind, locale, context, to_email=notification.to_email, to_name=recipient_name or ""
    )


async def deliver(
    session: AsyncSession,
    notification_id: uuid.UUID,
    *,
    settings: Settings | None = None,
    mailer: Mailer | None = None,
) -> NotificationStatus:
    """Выписать токен, собрать письмо и отправить. Повтор по той же строке безвреден.

    Ошибка почты — не ошибка данных: строка остаётся `pending`, исключение летит
    в procrastinate, он повторит задачу.
    """
    settings = settings or get_settings()
    mailer = mailer or get_mailer(settings)
    notification = await repo.get(session, notification_id)
    if notification is None:
        log.warning("notification_missing", notification_id=str(notification_id))
        return NotificationStatus.SKIPPED
    if notification.status != NotificationStatus.PENDING:
        return NotificationStatus(notification.status)

    token: str | None = None
    if notification.email_token_id is not None:
        token = await auth.issue_token(session, notification.email_token_id, settings)
        if token is None:
            # Ссылку уже использовали или отозвали — письмо больше не нужно.
            notification.status = NotificationStatus.SKIPPED
            await session.commit()
            log.info("notification_skipped", notification_id=str(notification.id))
            return NotificationStatus.SKIPPED

    letter = build_letter(notification, settings, token)
    notification.attempts += 1
    try:
        await mailer.send(letter)
    except MailerError as exc:
        notification.last_error = str(exc)[:500]
        if notification.attempts >= MAX_ATTEMPTS:
            notification.status = NotificationStatus.FAILED
        await session.commit()
        # В журнал — вид письма и получатель по id, не адрес и не ссылка.
        log.warning(
            "notification_failed",
            notification_id=str(notification.id),
            kind=notification.kind,
            attempts=notification.attempts,
        )
        raise

    notification.status = NotificationStatus.SENT
    notification.sent_at = datetime.now(UTC)
    notification.last_error = ""
    await session.commit()
    log.info(
        "notification_sent",
        notification_id=str(notification.id),
        kind=notification.kind,
        locale=notification.locale,
    )
    return NotificationStatus.SENT


async def pending_to_resend(session: AsyncSession) -> list[uuid.UUID]:
    return await repo.stale_pending(session, older_than=STALE_AFTER, limit=STALE_BATCH)
