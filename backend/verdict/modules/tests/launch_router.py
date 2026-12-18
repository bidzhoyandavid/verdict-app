"""API задачи на разработку, запуска и остановки: /api/v1/tests/{id}/… (S16, S10, S10b).

Роль — зависимостью из матрицы раздела 16; «автор, аналитик или владелец»,
«одобряющий команды» и «тот, кто просил» — сервисом, потому что это отношение к
тесту. Видимость теста проверяется раньше обоих, на весь роутер сразу.

Даты приходят и уходят сутками по поясу компании: экран их не пересчитывает,
иначе у людей в разных поясах тест заканчивался бы в разные дни.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, status

from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.tests import devtask, launch, service
from verdict.modules.tests.deps import ViewTests, VisibleTest, commit_and_notify, visible_test
from verdict.modules.tests.models import PlanChangeStatus, StopReason, Test, TestStatus
from verdict.modules.tests.review_router import ReviewTests, change_out
from verdict.modules.tests.router import ManageTests, test_out
from verdict.modules.tests.schemas import (
    ChangeDecisionIn,
    ChangePreviewIn,
    ChangePreviewOut,
    ChangeRequestIn,
    ChangeRequestOut,
    DevTaskIn,
    DevTaskOut,
    DevTaskParameters,
    LaunchIn,
    PlannedStartIn,
    RunOut,
    StopIn,
    TestOut,
)

router = APIRouter(prefix="/tests/{test_id}", tags=["run"], dependencies=[Depends(visible_test)])


def _now() -> datetime:
    return datetime.now(UTC)


@router.get("/run", response_model=RunOut)
async def get_run(test: VisibleTest, session: DbSession, principal: ViewTests) -> RunOut:
    """Экран S10: даты, просьбы об изменении и что можно сделать этому человеку."""
    state = await launch.overview(session, test=test, actor=principal.user, now=_now())
    return RunOut(
        timezone=state.timezone,
        today=state.today,
        planned_start=test.planned_start,
        started_on=test.started_on,
        planned_stop=test.planned_stop,
        duration_days=state.duration_days,
        stopped_at=test.stopped_at,
        stop_reason=StopReason(test.stop_reason) if test.stop_reason else None,
        stop_details=test.stop_details,
        decision_overdue=state.decision_overdue,
        can_manage=state.can_manage,
        can_decide=state.can_decide,
        can_withdraw=state.can_withdraw,
        changes=[
            ChangeRequestOut(
                id=item.change.id,
                status=PlanChangeStatus(item.change.status),
                reason=item.change.reason,
                requested_by=item.change.requested_by,
                base_number=item.base.number,
                number=item.version.number,
                version_id=item.version.id,
                planned_stop=item.planned_stop,
                diff=[change_out(change) for change in item.diff],
                created_at=item.change.created_at,
                closed_at=item.change.closed_at,
            )
            for item in state.changes
        ],
    )


@router.get("/dev-task", response_model=DevTaskOut)
async def get_dev_task(test: VisibleTest, session: DbSession, principal: ViewTests) -> DevTaskOut:
    """Экран S16: текст задачи и параметры из действующего плана."""
    return await _dev_task_out(session, principal, test)


@router.put("/dev-task", response_model=DevTaskOut)
async def save_dev_task(
    test_id: uuid.UUID, payload: DevTaskIn, session: DbSession, principal: ManageTests
) -> DevTaskOut:
    """Правка руками; о логировании и критериях узнаёт проверявший аналитик."""
    await devtask.save(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        revision=payload.revision,
        fields=payload.model_dump(exclude={"revision"}, exclude_none=True),
    )
    await commit_and_notify(session)
    test = await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    return await _dev_task_out(session, principal, test)


@router.post("/launch", response_model=TestOut)
async def start(
    test_id: uuid.UUID, payload: LaunchIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """«Отметить запуск»: дата факта; остановка считается из срока плана."""
    test = await launch.start(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        started_on=payload.started_on,
        planned_stop=payload.planned_stop,
        now=_now(),
    )
    await commit_and_notify(session)
    return await test_out(session, principal, test)


@router.put("/launch/planned-start", response_model=TestOut)
async def move_start(
    test_id: uuid.UUID, payload: PlannedStartIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """Сдвиг запуска одобренного теста: сразу, без новой версии (15.3)."""
    test = await launch.move_start(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        planned_start=payload.planned_start,
        reason=payload.reason,
        now=_now(),
    )
    await commit_and_notify(session)
    return await test_out(session, principal, test)


@router.post("/plan-changes/preview", response_model=ChangePreviewOut)
async def preview_change(
    test_id: uuid.UUID, payload: ChangePreviewIn, session: DbSession, principal: ManageTests
) -> ChangePreviewOut:
    """«Пересчёт мощности» до отправки (S10b): ничего не сохраняет."""
    preview = await launch.preview_change(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        version_id=payload.version_id,
        fields=payload.fields,
        answers=payload.answers,
        now=_now(),
    )
    return ChangePreviewOut(
        diff=[change_out(change) for change in preview.diff],
        planned_stop=preview.planned_stop,
        needs_approval=preview.needs_approval,
    )


@router.post("/plan-changes", response_model=TestOut, status_code=status.HTTP_201_CREATED)
async def request_change(
    test_id: uuid.UUID, payload: ChangeRequestIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """Просьба изменить план; правка одобряющего аналитика действует сразу."""
    await launch.request_change(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        version_id=payload.version_id,
        fields=payload.fields,
        answers=payload.answers,
        reason=payload.reason,
        now=_now(),
    )
    return await _saved(session, principal, test_id)


@router.post("/plan-changes/{change_id}/approve", response_model=TestOut)
async def approve_change(
    test_id: uuid.UUID,
    change_id: uuid.UUID,
    payload: ChangeDecisionIn,
    session: DbSession,
    principal: ReviewTests,
) -> TestOut:
    await launch.approve_change(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        change_id=change_id,
        comment=payload.comment,
        now=_now(),
    )
    return await _saved(session, principal, test_id)


@router.post("/plan-changes/{change_id}/return", response_model=TestOut)
async def return_change(
    test_id: uuid.UUID,
    change_id: uuid.UUID,
    payload: ChangeDecisionIn,
    session: DbSession,
    principal: ReviewTests,
) -> TestOut:
    """Отказ с комментарием: действует прежний план."""
    await launch.return_change(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        change_id=change_id,
        comment=payload.comment,
        now=_now(),
    )
    return await _saved(session, principal, test_id)


@router.post("/plan-changes/{change_id}/withdraw", response_model=TestOut)
async def withdraw_change(
    test_id: uuid.UUID, change_id: uuid.UUID, session: DbSession, principal: ManageTests
) -> TestOut:
    await launch.withdraw_change(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        change_id=change_id,
        now=_now(),
    )
    return await _saved(session, principal, test_id)


@router.post("/stop", response_model=TestOut)
async def stop_early(
    test_id: uuid.UUID, payload: StopIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """«Остановить досрочно» (S10b): причина и подробности обязательны."""
    await launch.stop_early(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        reason=payload.reason,
        details=payload.details,
        now=_now(),
    )
    return await _saved(session, principal, test_id)


async def _dev_task_out(session: DbSession, principal: Principal, test: Test) -> DevTaskOut:
    found = await devtask.view(session, test=test)
    task = found.task
    return DevTaskOut(
        revision=task.revision if task else 0,
        flag_key=task.flag_key if task else "",
        summary=task.summary if task else "",
        logging=task.logging if task else "",
        acceptance=task.acceptance if task else "",
        parameters=DevTaskParameters(**found.parameters) if found.parameters else None,
        outdated=found.outdated,
        can_edit=(
            TestStatus(test.status) is TestStatus.APPROVED
            and launch.may_manage(test, principal.user)
        ),
        updated_by=task.updated_by if task else None,
        updated_at=task.updated_at if task else None,
    )


async def _saved(session: DbSession, principal: ManageTests, test_id: uuid.UUID) -> TestOut:
    await commit_and_notify(session)
    test = await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    return await test_out(session, principal, test)
