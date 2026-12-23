"""Письма о тесте (S15, N3): кому и о чём.

Строка письма пишется в той же транзакции, что и само действие: «одобрено» без
письма автору или письмо об отменённом действии невозможны. Отправку в очередь
ставит вызывающий после commit — `notify.deliver_queued`.

Отключённым и ещё не вошедшим не пишем. Язык письма — язык получателя.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.workdays import add_working_days
from verdict.modules.notify import service as notify
from verdict.modules.notify.models import NotificationKind
from verdict.modules.org import service as org
from verdict.modules.tests import plan_diff, repo
from verdict.modules.tests.models import (
    Approval,
    ApprovalDecision,
    PlanChange,
    Test,
    TestDecision,
)

# Правило 15.4.
REMIND_AFTER_WORKING_DAYS = 2


async def review_requested(
    session: AsyncSession, *, test: Test, reviewers: Sequence[uuid.UUID]
) -> None:
    """«Нужна проверка» — выбранному аналитику, а без выбора всему пулу."""
    await _send(
        session,
        test=test,
        to=[test.reviewer_id] if test.reviewer_id else reviewers,
        kind=NotificationKind.DESIGN_REVIEW_REQUESTED,
        actor_id=test.author_id,
        payload={"comment": test.review_comment},
    )


async def review_taken(session: AsyncSession, *, test: Test) -> None:
    await _send(
        session,
        test=test,
        to=[test.author_id],
        kind=NotificationKind.DESIGN_REVIEW_TAKEN,
        actor_id=test.reviewer_id,
    )


async def plan_changed(
    session: AsyncSession,
    *,
    test: Test,
    actor_id: uuid.UUID,
    changes: Sequence[plan_diff.Change],
) -> None:
    """Список «было — стало» автору (S9b-3). Значения — поля плана, не данные."""
    await _send(
        session,
        test=test,
        to=[test.author_id],
        kind=NotificationKind.DESIGN_PLAN_CHANGED,
        actor_id=actor_id,
        payload={"changes": _change_lines(changes)},
    )


async def decided(session: AsyncSession, *, test: Test, approval: Approval) -> None:
    returned = approval.decision == ApprovalDecision.RETURNED
    await _send(
        session,
        test=test,
        to=[test.author_id],
        kind=NotificationKind.DESIGN_RETURNED if returned else NotificationKind.DESIGN_APPROVED,
        actor_id=approval.reviewer_id,
        payload={"comment": approval.comment, "fields": list(approval.field_refs)},
    )


async def change_requested(
    session: AsyncSession,
    *,
    test: Test,
    change: PlanChange,
    approvers: Sequence[uuid.UUID],
    diff: Sequence[plan_diff.Change],
) -> None:
    """Просьба изменить план — проверявшему дизайн, а если его нет, всему пулу."""
    await _send(
        session,
        test=test,
        to=_reviewer_or_pool(test, approvers),
        kind=NotificationKind.PLAN_CHANGE_REQUESTED,
        actor_id=change.requested_by,
        payload={"reason": change.reason, "changes": _change_lines(diff)},
    )


async def change_decided(
    session: AsyncSession,
    *,
    test: Test,
    change: PlanChange,
    approval: Approval,
    diff: Sequence[plan_diff.Change] = (),
) -> None:
    """Решение — автору теста и тому, кто просил. Сам себе аналитик не пишет."""
    returned = approval.decision == ApprovalDecision.RETURNED
    await _send(
        session,
        test=test,
        to=[
            user_id
            for user_id in (test.author_id, change.requested_by)
            if user_id != approval.reviewer_id
        ],
        kind=NotificationKind.PLAN_CHANGE_RETURNED
        if returned
        else NotificationKind.PLAN_CHANGE_APPROVED,
        actor_id=approval.reviewer_id,
        payload={
            "comment": approval.comment,
            "changes": _change_lines(diff),
            "planned_stop": _iso(test.planned_stop),
        },
    )


async def change_overdue(
    session: AsyncSession, *, test: Test, change: PlanChange, approvers: Sequence[uuid.UUID]
) -> None:
    """Дата остановки пришла, а решения нет: всем, кто может его принять или ускорить."""
    await _send(
        session,
        test=test,
        to=[*approvers, test.author_id, change.requested_by],
        kind=NotificationKind.PLAN_CHANGE_OVERDUE,
        actor_id=change.requested_by,
        payload={"reason": change.reason, "planned_stop": _iso(test.planned_stop)},
    )


async def analysis_due(session: AsyncSession, *, test: Test) -> None:
    await _send(
        session,
        test=test,
        to=[test.author_id, test.reviewer_id],
        kind=NotificationKind.ANALYSIS_DUE,
        actor_id=None,
        payload={"planned_stop": _iso(test.planned_stop)},
    )


async def analysis_confirmation_needed(
    session: AsyncSession,
    *,
    test: Test,
    actor_id: uuid.UUID,
    signers: Sequence[uuid.UUID],
    deviations: int,
) -> None:
    """Прогон с отклонениями ждёт подписавшего план (15.5). Себе не пишем."""
    await _send(
        session,
        test=test,
        to=[user_id for user_id in signers if user_id != actor_id],
        kind=NotificationKind.ANALYSIS_CONFIRMATION_NEEDED,
        actor_id=actor_id,
        payload={"deviations": deviations},
    )


async def conclusion_review_needed(
    session: AsyncSession, *, test: Test, reviewers: Sequence[uuid.UUID]
) -> None:
    """Анализ готов — подписавшему план (S11, S15, 15.4); автор вывод не одобряет."""
    await _send(
        session,
        test=test,
        to=[user_id for user_id in reviewers if user_id != test.author_id],
        kind=NotificationKind.CONCLUSION_REVIEW_NEEDED,
        actor_id=None,
    )


async def conclusion_decided(session: AsyncSession, *, test: Test, approval: Approval) -> None:
    """Вывод одобрен — автору пора решать (S14); возвращён — повторный анализ (S11a)."""
    returned = approval.decision == ApprovalDecision.RETURNED
    await _send(
        session,
        test=test,
        to=[test.author_id],
        kind=NotificationKind.CONCLUSION_RETURNED
        if returned
        else NotificationKind.CONCLUSION_APPROVED,
        actor_id=approval.reviewer_id,
        payload={"comment": approval.comment},
    )


async def test_decided(
    session: AsyncSession, *, test: Test, decision: TestDecision, reviewer_id: uuid.UUID | None
) -> None:
    """Решение принято (S14) — автору и проверявшему вывод; сам себе решивший не пишет."""
    await _send(
        session,
        test=test,
        to=[
            user_id
            for user_id in (test.author_id, reviewer_id)
            if user_id is not None and user_id != decision.decided_by
        ],
        kind=NotificationKind.TEST_DECIDED,
        actor_id=decision.decided_by,
        payload={"decision": decision.kind, "reason": decision.reason},
    )


async def stopped_early(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID, approvers: Sequence[uuid.UUID]
) -> None:
    people = [*_reviewer_or_pool(test, approvers), test.author_id]
    await _send(
        session,
        test=test,
        to=[user_id for user_id in people if user_id != actor_id],
        kind=NotificationKind.STOPPED_EARLY,
        actor_id=actor_id,
        payload={"stop_reason": test.stop_reason, "details": test.stop_details},
    )


async def dev_task_edited(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID, sections: Sequence[str]
) -> None:
    """Руками поправили логирование или критерии готовности — проверявшему (S16)."""
    await _send(
        session,
        test=test,
        to=[test.reviewer_id],
        kind=NotificationKind.DEV_TASK_EDITED,
        actor_id=actor_id,
        payload={"fields": list(sections)},
    )


def _reviewer_or_pool(test: Test, approvers: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Кто проверял дизайн; если он больше не одобряет в команде — все одобряющие."""
    if test.reviewer_id is not None and test.reviewer_id in approvers:
        return [test.reviewer_id]
    return list(approvers)


def _change_lines(changes: Sequence[plan_diff.Change]) -> list[dict[str, Any]]:
    return [
        {
            "group": change.group.value,
            "field": change.field,
            "before": change.before,
            "after": change.after,
        }
        for change in changes
    ]


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


async def remind_overdue(session: AsyncSession, *, now: datetime) -> int:
    """Напомнить о тестах, которые 2 рабочих дня никто не взял (15.4, N14).

    Работает по всем компаниям сразу: это плановая задача воркера, а не запрос
    пользователя. Письма каждого теста идут только людям его компании.
    """
    # Два рабочих дня не короче двух календарных; сутки запаса — на перевод часов.
    candidates = await repo.lock_untaken_reviews(
        session, sent_before=now - timedelta(days=REMIND_AFTER_WORKING_DAYS - 1)
    )
    reminded = 0
    for test in candidates:
        if not await org.is_company_active(session, test.company_id):
            continue
        zone = await org.company_zone(session, test.company_id)
        if add_working_days(test.status_changed_at, REMIND_AFTER_WORKING_DAYS, zone=zone) > now:
            continue
        await _overdue(session, test=test)
        test.review_reminded_at = now.astimezone(UTC)
        reminded += 1
    await session.flush()
    return reminded


async def _overdue(session: AsyncSession, *, test: Test) -> None:
    approvers = [
        user_id
        for user_id in await org.active_approver_ids(
            session, company_id=test.company_id, team_id=test.team_id
        )
        if user_id != test.author_id
    ]
    # Тест, отправленный конкретному аналитику, другие взять не могут: звать их
    # незачем. Если он больше не одобряет, тест снова доступен всему пулу.
    if test.reviewer_id in approvers:
        approvers = [test.reviewer_id]
    owners = await org.active_owner_ids(session, test.company_id)
    await _send(
        session,
        test=test,
        to=[*approvers, *owners],
        kind=NotificationKind.DESIGN_REVIEW_OVERDUE,
        actor_id=test.author_id,
        payload={"working_days": REMIND_AFTER_WORKING_DAYS},
    )


async def _send(
    session: AsyncSession,
    *,
    test: Test,
    to: Sequence[uuid.UUID | None],
    kind: NotificationKind,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any] | None = None,
) -> None:
    actor = (
        await org.get_user(session, company_id=test.company_id, user_id=actor_id)
        if actor_id is not None
        else None
    )
    # Владелец может быть и одобряющим команды: письмо ему нужно одно.
    for user_id in dict.fromkeys(to):
        if user_id is None:
            continue
        await notify.queue_test_event(
            session,
            company_id=test.company_id,
            user_id=user_id,
            test_id=test.id,
            kind=kind,
            payload={
                "test_name": test.title,
                "actor_name": (actor.name or actor.email) if actor else None,
                **(payload or {}),
            },
        )
