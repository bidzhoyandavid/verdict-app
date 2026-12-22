"""Запуск, изменение плана после одобрения и остановка (L1, N15, правило 15.3).

Сдвиг запуска применяется сразу. Всё, что меняет план, — новая версия и
повторное одобрение: пока его нет, тест живёт по прежней версии и статуса не
меняет. Аналитик, который одобряет в команде и не автор, подписывает свою
правку сам.

Время передаётся параметром `now`: даты теста — сутки по поясу компании, и
проверять их нужно на любой момент, а не только на сегодня.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, ForbiddenError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.org import service as org
from verdict.modules.org.models import User
from verdict.modules.org.permissions import Permission, can
from verdict.modules.tests import letters, plan_diff, repo, review, service, transitions
from verdict.modules.tests.models import (
    ApprovalDecision,
    ApprovalKind,
    PlanChange,
    PlanChangeStatus,
    StopReason,
    Test,
    TestPlanVersion,
    TestStatus,
)

register_messages(
    {
        "launch_not_allowed": {
            "ru": "Запускать, менять и останавливать тест может автор, аналитик или владелец.",
            "en": "Only the author, an analyst or an owner can launch, change or stop the test.",
        },
        "test_not_approved": {
            "ru": "Это можно сделать, только пока тест одобрен и ещё не запущен.",
            "en": "This is possible only while the test is approved and not launched yet.",
        },
        "extend_not_longer": {
            "ru": "Продление — срок длиннее нынешнего.",
            "en": "An extension needs a longer duration than now.",
        },
        "test_not_running": {
            "ru": "Тест сейчас не идёт.",
            "en": "The test is not running.",
        },
        "start_date_invalid": {
            "ru": "Дата запуска — не раньше одобрения плана и не позже сегодняшнего дня.",
            "en": "The launch date must not be before the plan approval or after today.",
        },
        "planned_start_in_past": {
            "ru": "Плановый запуск не может быть в прошлом.",
            "en": "The planned launch cannot be in the past.",
        },
        "stop_date_required": {
            "ru": "В плане нет срока: укажите плановую дату остановки позже запуска.",
            "en": "The plan has no duration: give a planned stop date after the launch.",
        },
        "stop_date_fixed": {
            "ru": "Срок задан одобренным планом: другой срок — это изменение плана.",
            "en": "The approved plan sets the duration: another one is a plan change.",
        },
        "stop_date_in_past": {
            "ru": "По новому сроку тест закончился бы в прошлом.",
            "en": "With the new duration the test would have ended in the past.",
        },
        "change_reason_required": {
            "ru": "Укажите причину.",
            "en": "Give the reason.",
        },
        "plan_change_pending": {
            "ru": "Изменение плана уже ждёт решения аналитика.",
            "en": "A plan change is already waiting for an analyst.",
        },
        "plan_change_not_pending": {
            "ru": "Эта просьба уже закрыта.",
            "en": "This request is already closed.",
        },
        "plan_change_not_yours": {
            "ru": "Отозвать просьбу может только тот, кто её подал.",
            "en": "Only the person who made the request can withdraw it.",
        },
        "stop_details_required": {
            "ru": "Опишите подробно, почему тест останавливают.",
            "en": "Describe why the test is being stopped.",
        },
    }
)

CHANGEABLE = frozenset({TestStatus.APPROVED, TestStatus.RUNNING})


# --- запуск и даты ------------------------------------------------------------------------


async def start(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    started_on: date,
    planned_stop: date | None = None,
    now: datetime,
) -> Test:
    """«Отметить запуск» (S10, S16): факт, а не план, поэтому дата не из будущего.

    `planned_stop` нужен только плану без срока: без суточного трафика расчёт
    его не даёт, а тест без даты остановки никогда не напомнил бы о себе.
    """
    test = await lock_managed(session, company_id=company_id, actor_id=actor_id, test_id=test_id)
    _require_status(test, TestStatus.APPROVED)
    await _require_no_pending(session, test=test)

    zone = await org.company_zone(session, test.company_id)
    approved_on = test.status_changed_at.astimezone(zone).date()
    if not approved_on <= started_on <= now.astimezone(zone).date():
        raise ConflictError("start_date_invalid")

    days = duration_of(await _plan_in_force(session, test=test))
    if days is not None:
        if planned_stop is not None:
            raise ConflictError("stop_date_fixed")
        planned_stop = started_on + timedelta(days=days)
    elif planned_stop is None or planned_stop <= started_on:
        raise ConflictError("stop_date_required")

    test.started_on = started_on
    test.started_at = _midnight(started_on, zone)
    test.planned_stop = planned_stop
    return await transitions.move(
        session,
        test=test,
        target=TestStatus.RUNNING,
        actor_id=actor_id,
        details={"started_on": started_on.isoformat(), "planned_stop": planned_stop.isoformat()},
    )


async def move_start(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    planned_start: date,
    reason: str,
    now: datetime,
) -> Test:
    """Сдвиг даты запуска (15.3): сразу, с записью в журнал, без новой версии."""
    test = await lock_managed(session, company_id=company_id, actor_id=actor_id, test_id=test_id)
    _require_status(test, TestStatus.APPROVED)
    text = _require_reason(reason)
    if planned_start < now.astimezone(await org.company_zone(session, test.company_id)).date():
        raise ConflictError("planned_start_in_past")
    before, test.planned_start = test.planned_start, planned_start
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.planned_start",
        object_type="test",
        object_id=test.id,
        details={
            "from": before.isoformat() if before else None,
            "to": planned_start.isoformat(),
            "reason": text,
        },
    )
    return test


# --- изменение плана ----------------------------------------------------------------------


async def request_change(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
    reason: str,
    now: datetime,
) -> PlanChange:
    """Новая версия поверх действующей и просьба её одобрить (15.3).

    `version_id` — версия, которую человек видел на экране. Версия SQL метрики
    остаётся той, по которой тест одобрен: каталог на него не влияет (15.2).
    """
    test = await lock_managed(session, company_id=company_id, actor_id=actor_id, test_id=test_id)
    if TestStatus(test.status) not in CHANGEABLE:
        raise ConflictError("test_not_running")
    return await _propose(
        session,
        test=test,
        actor_id=actor_id,
        version_id=version_id,
        fields=fields,
        answers=answers,
        reason=reason,
        now=now,
    )


async def request_extension(
    session: AsyncSession,
    *,
    test: Test,
    actor_id: uuid.UUID,
    duration_days: int,
    reason: str,
    now: datetime,
) -> PlanChange:
    """«Продлить» в решении (S14, 15.3): новая версия с длинным сроком на одобрение.

    Тест ждёт в «Вывод готов»; одобрят — снова идёт до новой даты. Право решать и
    статус проверяет вызывающий (`analysis/decision.py`).
    """
    base = await _plan_in_force(session, test=test)
    current = duration_of(base)
    if current is not None and duration_days <= current:
        raise ConflictError("extend_not_longer", {"days": current})
    return await _propose(
        session,
        test=test,
        actor_id=actor_id,
        version_id=base.id,
        fields={"duration_days": duration_days},
        answers=None,
        reason=reason,
        now=now,
    )


async def _propose(
    session: AsyncSession,
    *,
    test: Test,
    actor_id: uuid.UUID,
    version_id: uuid.UUID,
    fields: dict[str, Any],
    answers: dict[str, Any] | None,
    reason: str,
    now: datetime,
) -> PlanChange:
    company_id = test.company_id
    text = _require_reason(reason)
    await _require_no_pending(session, test=test)
    base = await _plan_in_force(session, test=test)
    if base.id != version_id:
        raise ConflictError("plan_version_stale")
    reviewers = await review.eligible_reviewers(session, test=test)
    if not reviewers:
        raise ConflictError("no_reviewers")

    version = await service.append_version(
        session,
        test=test,
        actor_id=actor_id,
        draft=service.merge_edit(base, fields=fields, answers=answers),
    )
    diff = await _check_change(session, test=test, base=base, version=version, now=now)
    await service.freeze_plan_version(
        session, company_id=company_id, actor_id=actor_id, version_id=version.id
    )

    change = PlanChange(
        test_id=test.id,
        company_id=company_id,
        base_version_id=base.id,
        version_id=version.id,
        requested_by=actor_id,
        reason=text,
        status=PlanChangeStatus.PENDING,
    )
    session.add(change)
    await session.flush()
    _record(session, change=change, actor_id=actor_id, action="requested")
    if actor_id in reviewers:
        await _approve(session, test=test, change=change, actor_id=actor_id, comment="", now=now)
    else:
        await letters.change_requested(
            session, test=test, change=change, approvers=reviewers, diff=diff
        )
    return change


@dataclass(frozen=True, slots=True)
class Preview:
    diff: list[plan_diff.Change]
    planned_stop: date | None
    # Подписать должен другой человек; иначе правка подействует сразу.
    needs_approval: bool


async def preview_change(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
    now: datetime,
) -> Preview:
    """Что изменится, если отправить эту правку (S10b). Отказы — те же, что у неё."""
    test = await service.get_test(session, company_id=company_id, test_id=test_id)
    await require_manager(session, test=test, actor_id=actor_id)
    if TestStatus(test.status) not in CHANGEABLE:
        raise ConflictError("test_not_running")
    base = await _plan_in_force(session, test=test)
    if base.id != version_id:
        raise ConflictError("plan_version_stale")
    draft = service.merge_edit(base, fields=fields, answers=answers)
    # В сессию не добавляется: это черновик для сравнения, не строка.
    shown = TestPlanVersion(
        test_id=test.id,
        company_id=company_id,
        plan=draft.plan,
        estimate=draft.estimate,
        answers=draft.answers,
        metric_version_id=draft.metric_version_id,
        baseline_run_id=draft.baseline_run_id,
    )
    diff = await _check_change(session, test=test, base=base, version=shown, now=now)
    return Preview(
        diff=diff,
        planned_stop=_stop_under(test, base=base, version=shown),
        needs_approval=actor_id not in await review.eligible_reviewers(session, test=test),
    )


async def approve_change(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    change_id: uuid.UUID,
    comment: str = "",
    now: datetime,
) -> PlanChange:
    """Повторное одобрение: действующей становится предложенная версия."""
    test, change = await _open_change(
        session, company_id=company_id, test_id=test_id, change_id=change_id
    )
    await review.require_eligible(session, test=test, actor_id=actor_id)
    await _approve(
        session, test=test, change=change, actor_id=actor_id, comment=comment.strip(), now=now
    )
    return change


async def return_change(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    change_id: uuid.UUID,
    comment: str,
    now: datetime,
) -> PlanChange:
    """Отказ: действует прежний план. Если его срок уже вышел — пора анализировать."""
    test, change = await _open_change(
        session, company_id=company_id, test_id=test_id, change_id=change_id
    )
    await review.require_eligible(session, test=test, actor_id=actor_id)
    text = comment.strip()
    if not text:
        raise ConflictError("return_comment_required")
    approval = await review.record_decision(
        session,
        test=test,
        version=await _version(session, test=test, version_id=change.version_id),
        actor_id=actor_id,
        decision=ApprovalDecision.RETURNED,
        comment=text,
        kind=ApprovalKind.PLAN_CHANGE,
    )
    _close(change, PlanChangeStatus.RETURNED, now=now)
    await letters.change_decided(session, test=test, change=change, approval=approval)
    await _finish_if_due(session, test=test, now=now)
    return change


async def withdraw_change(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    change_id: uuid.UUID,
    now: datetime,
) -> PlanChange:
    test, change = await _open_change(
        session, company_id=company_id, test_id=test_id, change_id=change_id
    )
    if change.requested_by != actor_id:
        raise ForbiddenError("plan_change_not_yours")
    _close(change, PlanChangeStatus.WITHDRAWN, now=now)
    _record(session, change=change, actor_id=actor_id, action="withdrawn")
    await _finish_if_due(session, test=test, now=now)
    return change


# --- остановка ----------------------------------------------------------------------------


async def stop_early(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    reason: StopReason,
    details: str,
    now: datetime,
) -> Test:
    """Досрочная остановка (S10b): одобрения не ждёт, но причина обязательна.

    Тест, который вредит, останавливают сразу — поэтому и висящая просьба об
    изменении не мешает, а закрывается.
    """
    test = await lock_managed(session, company_id=company_id, actor_id=actor_id, test_id=test_id)
    _require_status(test, TestStatus.RUNNING)
    text = details.strip()
    if not text:
        raise ConflictError("stop_details_required")
    change = await repo.pending_change(session, company_id=company_id, test_id=test.id)
    if change is not None:
        _close(change, PlanChangeStatus.CANCELLED, now=now)
        _record(session, change=change, actor_id=actor_id, action="cancelled")
    test.stopped_at = now.astimezone(UTC)
    test.stop_reason = reason
    test.stop_details = text
    await transitions.move(
        session,
        test=test,
        target=TestStatus.STOPPED_EARLY,
        actor_id=actor_id,
        details={"reason": reason.value},
    )
    await letters.stopped_early(
        session,
        test=test,
        actor_id=actor_id,
        approvers=await review.eligible_reviewers(session, test=test),
    )
    return test


async def finish_due(session: AsyncSession, *, now: datetime) -> list[Test]:
    """Плановая задача: тесты, чья дата остановки наступила (L2), — по всем компаниям.

    Тест с нерассмотренной просьбой остаётся идти: его судьбу решит аналитик.
    """
    # Самый ранний пояс живёт на 14 часов впереди UTC: отбираем с запасом, точную
    # дату проверяет каждый тест по поясу своей компании.
    candidates = await repo.lock_finishing(
        session, stop_by=now.astimezone(UTC).date() + timedelta(days=1)
    )
    finished = []
    for test in candidates:
        if not await org.is_company_active(session, test.company_id):
            continue
        change = await repo.pending_change(session, company_id=test.company_id, test_id=test.id)
        if change is not None:
            await _remind_to_decide(session, test=test, change=change, now=now)
            continue
        if await _finish_if_due(session, test=test, now=now):
            finished.append(test)
    return finished


# --- экран --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChangeView:
    change: PlanChange
    base: TestPlanVersion
    version: TestPlanVersion
    diff: list[plan_diff.Change]
    # Дата остановки, если просьбу одобрят; у закрытой — пусто.
    planned_stop: date | None


@dataclass(frozen=True, slots=True)
class Overview:
    """Экран S10 для конкретного человека. Даты — по поясу компании."""

    timezone: str
    today: date
    duration_days: int | None
    changes: list[ChangeView]
    # Дата остановки прошла, а тест держит нерассмотренная просьба.
    decision_overdue: bool
    can_manage: bool
    can_decide: bool
    can_withdraw: bool


async def overview(session: AsyncSession, *, test: Test, actor: User, now: datetime) -> Overview:
    zone = await org.company_zone(session, test.company_id)
    today = now.astimezone(zone).date()
    versions = {
        version.id: version
        for version in await repo.list_plan_versions(
            session, company_id=test.company_id, test_id=test.id
        )
    }
    changes = []
    pending = None
    for change in await repo.list_changes(session, company_id=test.company_id, test_id=test.id):
        base, version = versions[change.base_version_id], versions[change.version_id]
        is_open = change.status == PlanChangeStatus.PENDING
        if is_open:
            pending = change
        changes.append(
            ChangeView(
                change=change,
                base=base,
                version=version,
                diff=plan_diff.compare(base, version),
                planned_stop=_stop_under(test, base=base, version=version) if is_open else None,
            )
        )
    current = versions.get(test.approved_version_id) if test.approved_version_id else None
    active = TestStatus(test.status) in CHANGEABLE
    return Overview(
        timezone=zone.key,
        today=today,
        duration_days=duration_of(current) if current else None,
        changes=changes,
        decision_overdue=(
            pending is not None and test.planned_stop is not None and test.planned_stop <= today
        ),
        can_manage=active and may_manage(test, actor),
        can_decide=pending is not None
        and actor.id in await review.eligible_reviewers(session, test=test),
        can_withdraw=pending is not None and pending.requested_by == actor.id,
    )


# --- общее --------------------------------------------------------------------------------


def duration_of(version: TestPlanVersion) -> int | None:
    """Срок плана: заданный человеком, иначе расчётный."""
    days = (version.plan or {}).get("duration_days") or (version.estimate or {}).get("days")
    return int(days) if days else None


async def _approve(
    session: AsyncSession,
    *,
    test: Test,
    change: PlanChange,
    actor_id: uuid.UUID,
    comment: str,
    now: datetime,
) -> None:
    base = await _version(session, test=test, version_id=change.base_version_id)
    version = await _version(session, test=test, version_id=change.version_id)
    approval = await review.record_decision(
        session,
        test=test,
        version=version,
        actor_id=actor_id,
        decision=ApprovalDecision.APPROVED,
        comment=comment,
        kind=ApprovalKind.PLAN_CHANGE,
    )
    test.planned_stop = _stop_under(test, base=base, version=version)
    test.approved_version_id = version.id
    _close(change, PlanChangeStatus.APPROVED, now=now)
    if TestStatus(test.status) is TestStatus.CONCLUDED:
        await _resume(session, test=test, actor_id=actor_id, version=version)
    await letters.change_decided(
        session,
        test=test,
        change=change,
        approval=approval,
        diff=plan_diff.compare(base, version),
    )
    # Пока просьба ждала, и новая дата могла пройти: тогда тест сразу в анализ.
    await _finish_if_due(session, test=test, now=now)


async def _resume(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID, version: TestPlanVersion
) -> None:
    """Продление одобрено: тест снова идёт до новой даты.

    Прежняя остановка — досрочная или по сроку — больше не конец теста: её
    сведения уходят в журнал перехода, а следующий анализ возьмёт данные до
    новой даты и без пометки «остановлен досрочно».
    """
    details: dict[str, object] = {
        "plan_version": version.number,
        "planned_stop": test.planned_stop.isoformat() if test.planned_stop else None,
        "previous_stop": test.stopped_at.isoformat() if test.stopped_at else None,
        "previous_stop_reason": test.stop_reason,
        "previous_stop_details": test.stop_details,
    }
    test.stopped_at = None
    test.stop_reason = None
    test.stop_details = ""
    await transitions.move(
        session, test=test, target=TestStatus.RUNNING, actor_id=actor_id, details=details
    )


async def _check_change(
    session: AsyncSession,
    *,
    test: Test,
    base: TestPlanVersion,
    version: TestPlanVersion,
    now: datetime,
) -> list[plan_diff.Change]:
    """Пересчитать правку и убедиться, что её есть смысл подписывать."""
    await service.recompute(session, version=version)
    changes = plan_diff.compare(base, version)
    if not any(item.group is plan_diff.ChangeGroup.PLAN for item in changes):
        raise ConflictError("plan_unchanged")
    review.require_ready(version)
    stop = _stop_under(test, base=base, version=version)
    if stop != test.planned_stop and stop is not None:
        zone = await org.company_zone(session, test.company_id)
        if stop < now.astimezone(zone).date():
            raise ConflictError("stop_date_in_past")
    return changes


def _stop_under(test: Test, *, base: TestPlanVersion, version: TestPlanVersion) -> date | None:
    """Дата остановки по новой версии. Срок не изменился — дата прежняя:
    в плане без срока её назвали при запуске, и пересчитать её не из чего."""
    days = duration_of(version)
    if test.started_on is None or days is None or days == duration_of(base):
        return test.planned_stop
    return test.started_on + timedelta(days=days)


async def _remind_to_decide(
    session: AsyncSession, *, test: Test, change: PlanChange, now: datetime
) -> None:
    """Дата пришла, решения нет: один раз сказать, что тест его ждёт."""
    if change.overdue_notified_at is not None or not await _is_due(session, test=test, now=now):
        return
    await letters.change_overdue(
        session,
        test=test,
        change=change,
        approvers=await review.eligible_reviewers(session, test=test),
    )
    change.overdue_notified_at = now.astimezone(UTC)


async def _is_due(session: AsyncSession, *, test: Test, now: datetime) -> bool:
    if TestStatus(test.status) is not TestStatus.RUNNING or test.planned_stop is None:
        return False
    zone = await org.company_zone(session, test.company_id)
    return now.astimezone(zone).date() >= test.planned_stop


async def _finish_if_due(session: AsyncSession, *, test: Test, now: datetime) -> bool:
    if test.planned_stop is None or not await _is_due(session, test=test, now=now):
        return False
    zone = await org.company_zone(session, test.company_id)
    # Факт остановки — начало плановых суток, а не момент, когда дошла задача:
    # по этой границе этап 7 возьмёт данные.
    test.stopped_at = _midnight(test.planned_stop, zone)
    await transitions.move(
        session,
        test=test,
        target=TestStatus.ANALYSIS_DUE,
        actor_id=None,
        details={"planned_stop": test.planned_stop.isoformat()},
    )
    await letters.analysis_due(session, test=test)
    return True


def _midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


def _close(change: PlanChange, status: PlanChangeStatus, *, now: datetime) -> None:
    change.status = status
    change.closed_at = now.astimezone(UTC)


def _record(session: AsyncSession, *, change: PlanChange, actor_id: uuid.UUID, action: str) -> None:
    audit.record(
        session,
        company_id=change.company_id,
        actor_id=actor_id,
        action=f"test.plan_change.{action}",
        object_type="plan_change",
        object_id=change.id,
        details={"test_id": str(change.test_id), "version_id": str(change.version_id)},
    )


async def lock_managed(
    session: AsyncSession, *, company_id: uuid.UUID, actor_id: uuid.UUID, test_id: uuid.UUID
) -> Test:
    """Тест под блокировкой и право им управлять: автор, аналитик, владелец (16)."""
    test = await service.lock_test(session, company_id=company_id, test_id=test_id)
    await require_manager(session, test=test, actor_id=actor_id)
    return test


async def require_manager(session: AsyncSession, *, test: Test, actor_id: uuid.UUID) -> None:
    actor = await org.get_user(session, company_id=test.company_id, user_id=actor_id)
    if actor is None or not may_manage(test, actor):
        raise ForbiddenError("launch_not_allowed")


def may_manage(test: Test, actor: User) -> bool:
    return test.author_id == actor.id or can(actor.role, Permission.RUN_ANY_TEST)


async def _open_change(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, change_id: uuid.UUID
) -> tuple[Test, PlanChange]:
    test = await service.lock_test(session, company_id=company_id, test_id=test_id)
    change = await repo.pending_change(session, company_id=company_id, test_id=test.id)
    if change is None or change.id != change_id:
        raise ConflictError("plan_change_not_pending")
    return test, change


async def pending_change(session: AsyncSession, *, test: Test) -> PlanChange | None:
    """Открытая просьба изменить план, если есть: одна на тест."""
    return await repo.pending_change(session, company_id=test.company_id, test_id=test.id)


async def _require_no_pending(session: AsyncSession, *, test: Test) -> None:
    if await repo.pending_change(session, company_id=test.company_id, test_id=test.id):
        raise ConflictError("plan_change_pending")


def _require_status(test: Test, status: TestStatus) -> None:
    if TestStatus(test.status) is not status:
        raise ConflictError(
            "test_not_approved" if status is TestStatus.APPROVED else "test_not_running"
        )


def _require_reason(reason: str) -> str:
    text = reason.strip()
    if not text:
        raise ConflictError("change_reason_required")
    return text


async def _plan_in_force(session: AsyncSession, *, test: Test) -> TestPlanVersion:
    if test.approved_version_id is None:
        raise NotFoundError("test_plan_version")
    return await _version(session, test=test, version_id=test.approved_version_id)


async def _version(session: AsyncSession, *, test: Test, version_id: uuid.UUID) -> TestPlanVersion:
    version = await repo.get_plan_version(
        session, company_id=test.company_id, version_id=version_id
    )
    if version is None:
        raise NotFoundError("test_plan_version")
    return version
