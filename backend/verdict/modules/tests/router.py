"""API тестов и плана: /api/v1/tests/* (S6, S7, S8).

Компания — из сессии, никогда из запроса. Права — из матрицы раздела 16
зависимостью; «автор» проверяет сервис, потому что это свойство теста.

К модели и к хранилищу клиента api не ходит: чат ставит задачу воркеру
(`assistant/router.py`), а запрос базовых значений выполняет его инструмент.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, status

from verdict.modules.analysis import service as analysis
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission
from verdict.modules.tests import review, service
from verdict.modules.tests.deps import (
    ViewTests,
    VisibleTest,
    visible_team_ids,
    visible_test,
)
from verdict.modules.tests.models import BoardColumn, Test, TestPlanVersion, TestStatus
from verdict.modules.tests.schemas import (
    AnalysisPlanOut,
    BacklogIn,
    BoardOut,
    CardOut,
    ColumnOut,
    OverlapOut,
    PlanIn,
    PlanVersionOut,
    RejectIn,
    SimilarOut,
    TestIn,
    TestOut,
)

router = APIRouter(prefix="/tests", tags=["tests"])

# «Создавать тесты, вести дизайн» и «Смотреть тесты» — все три роли (раздел 16).
ManageTests = Annotated[Principal, Depends(requires(Permission.MANAGE_TESTS))]


def _card(
    test: Test, waiting_on: list[uuid.UUID], *, changing: bool, confirming: bool, zone: ZoneInfo
) -> CardOut:
    turn = review.turn_of(test, changing=changing, confirming=confirming)
    return CardOut(
        id=test.id,
        code=test.code,
        name=test.name,
        status=TestStatus(test.status),
        column=service.column_of(test),
        rejected_at=test.rejected_at,
        rejected_reason=test.rejected_reason,
        change=test.change,
        team_id=test.team_id,
        author_id=test.author_id,
        reviewer_id=test.reviewer_id,
        waiting_on=waiting_on,
        turn=turn,
        primary_metric_id=test.primary_metric_id,
        platform=test.platform,
        planned_start=test.planned_start,
        started_on=test.started_on,
        planned_stop=test.planned_stop,
        change_pending=changing,
        waiting_days=service.waiting_days(test),
        overdue=service.overdue(test, turn=turn, zone=zone),
        status_changed_at=test.status_changed_at,
    )


def plan_out(version: TestPlanVersion) -> PlanVersionOut:
    return PlanVersionOut(
        id=version.id,
        number=version.number,
        plan=dict(version.plan or {}),
        estimate=dict(version.estimate or {}),
        answers=dict(version.answers or {}),
        analysis=AnalysisPlanOut.model_validate(version.analysis) if version.analysis else None,
        metric_version_id=version.metric_version_id,
        example_version_id=version.example_version_id,
        baseline_run_id=version.baseline_run_id,
        created_by=version.created_by,
        created_at=version.created_at,
        frozen_at=version.frozen_at,
    )


async def test_out(session: DbSession, principal: Principal, test: Test) -> TestOut:
    company_id = principal.user.company_id
    latest = await service.current_plan(session, test=test)
    versions = await service.list_plan_versions(session, company_id=company_id, test_id=test.id)
    return TestOut(
        id=test.id,
        code=test.code,
        name=test.name,
        status=TestStatus(test.status),
        column=service.column_of(test),
        rejected_at=test.rejected_at,
        rejected_reason=test.rejected_reason,
        team_id=test.team_id,
        change=test.change,
        hypothesis=test.hypothesis,
        audience=test.audience,
        platform=test.platform,
        planned_start=test.planned_start,
        primary_metric_id=test.primary_metric_id,
        author_id=test.author_id,
        reviewer_id=test.reviewer_id,
        review_taken_at=test.review_taken_at,
        waiting_days=service.waiting_days(test),
        # Правит автор и только пока тест в дизайне или бэклоге: остальные
        # смотрят (S8). Фронт по этому полю прячет поля формы, а не по роли.
        can_edit=(
            test.author_id == principal.user.id
            and test.rejected_at is None
            and TestStatus(test.status) in service.DESIGN_STATUSES | {TestStatus.BACKLOG}
        ),
        missing_form=service.missing_form(test),
        missing_answers=service.missing_answers(latest),
        plan=plan_out(latest) if latest else None,
        plan_versions=len(versions),
    )


@router.get("", response_model=BoardOut)
async def board(
    session: DbSession,
    principal: ViewTests,
    team_id: uuid.UUID | None = None,
    mine: bool = False,
    waiting: bool = False,
) -> BoardOut:
    """Канбан (S6): колонки со счётчиками, карточки внутри.

    Колонку «Бэклог» показывает отдельный раздел, а не доска.

    `mine` — мои тесты, `waiting` — тесты, где следующий ход за мной (N2).
    """
    team_ids = await visible_team_ids(session, principal)
    if team_id is not None:
        # Фильтр сужает видимое, а не расширяет: чужая команда — пустая доска.
        team_ids = [team_id] if team_ids is None or team_id in team_ids else []
    tests = await service.list_tests(
        session, company_id=principal.user.company_id, team_ids=team_ids
    )
    if mine:
        tests = [test for test in tests if test.author_id == principal.user.id]
    changing = await service.tests_with_pending_change(
        session, company_id=principal.user.company_id, tests=tests
    )
    confirming = await analysis.awaiting_confirmation(
        session, company_id=principal.user.company_id, test_ids=[test.id for test in tests]
    )
    waiting_on = await review.waiting_on(
        session, tests=tests, changing=changing, confirming=confirming
    )
    if waiting:
        tests = [test for test in tests if principal.user.id in waiting_on[test.id]]

    zone = ZoneInfo(principal.company.timezone)
    by_column: dict[BoardColumn, list[CardOut]] = {column: [] for column in BoardColumn}
    for test in tests:
        card = _card(
            test,
            waiting_on[test.id],
            changing=test.id in changing,
            confirming=test.id in confirming,
            zone=zone,
        )
        by_column[card.column].append(card)
    return BoardOut(
        today=datetime.now(zone).date(),
        columns=[
            ColumnOut(column=column, count=len(cards), tests=cards)
            for column, cards in by_column.items()
        ],
    )


@router.post("", response_model=TestOut, status_code=status.HTTP_201_CREATED)
async def create_test(payload: TestIn, session: DbSession, principal: ManageTests) -> TestOut:
    """«Сохранить в бэклог» (S7): полная форма не обязательна."""
    test = await service.create_test(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        draft=_draft(payload),
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.post("/backlog", response_model=TestOut, status_code=status.HTTP_201_CREATED)
async def create_idea(payload: BacklogIn, session: DbSession, principal: ManageTests) -> TestOut:
    """«+ Идея в бэклог» (S6): название и пара слов."""
    test = await service.create_test(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        draft=service.TestDraft(name=payload.name, team_id=payload.team_id, change=payload.change),
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.get("/{test_id}", response_model=TestOut)
async def get_test(test: VisibleTest, session: DbSession, principal: ViewTests) -> TestOut:
    return await test_out(session, principal, test)


@router.patch("/{test_id}", response_model=TestOut)
async def update_test(
    test_id: uuid.UUID, payload: TestIn, session: DbSession, principal: ManageTests
) -> TestOut:
    test = await service.update_form(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        draft=_draft(payload),
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.delete("/{test_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_test(test_id: uuid.UUID, session: DbSession, principal: ManageTests) -> None:
    """Мягкое удаление: история и журнал остаются (раздел 14)."""
    test = await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    service.require_author(test, principal.user.id)
    await service.archive_test(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
    )
    await session.commit()


@router.post("/{test_id}/design", response_model=TestOut)
async def start_design(test_id: uuid.UUID, session: DbSession, principal: ManageTests) -> TestOut:
    """«Дальше: уточнения ассистента» (S7): бэклог → дизайн."""
    test = await service.start_design(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.post("/{test_id}/reject", response_model=TestOut)
async def reject_idea(
    test_id: uuid.UUID, payload: RejectIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """Идея из бэклога не стоит теста: остаётся там с причиной."""
    test = await service.reject_idea(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        reason=payload.reason,
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.post("/{test_id}/restore", response_model=TestOut)
async def restore_idea(test_id: uuid.UUID, session: DbSession, principal: ManageTests) -> TestOut:
    """Отклонённая идея снова в работе."""
    test = await service.restore_idea(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.post("/{test_id}/backlog", response_model=TestOut)
async def back_to_backlog(
    test_id: uuid.UUID, session: DbSession, principal: ManageTests
) -> TestOut:
    """«Вернуть в бэклог» (S8): версии плана остаются на месте."""
    test = await service.back_to_backlog(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
    )
    await session.commit()
    return await test_out(session, principal, test)


@router.get(
    "/{test_id}/plan/versions",
    response_model=list[PlanVersionOut],
    dependencies=[Depends(visible_test)],
)
async def plan_versions(
    test_id: uuid.UUID, session: DbSession, principal: ViewTests
) -> list[PlanVersionOut]:
    """История плана (H1): сверху последняя версия, как на экране (S8)."""
    versions = await service.list_plan_versions(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [plan_out(version) for version in versions]


@router.patch("/{test_id}/plan", response_model=TestOut)
async def update_plan(
    test_id: uuid.UUID, payload: PlanIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """Правка поля плана (S8): новая версия и пересчёт предрасчёта.

    Пересчёт здесь, а не отдельной кнопкой: поле плана меняет числа, и
    показывать рядом с новым полем старую выборку значит врать экраном.
    """
    company_id = principal.user.company_id
    test = await service.get_test(session, company_id=company_id, test_id=test_id)
    service.require_author(test, principal.user.id)

    version = await service.update_plan_fields(
        session,
        company_id=company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        fields=payload.fields,
        answers=payload.answers,
    )
    if payload.recompute:
        await service.recompute(session, version=version)
    await session.commit()
    return await test_out(session, principal, test)


@router.get(
    "/{test_id}/overlaps", response_model=list[OverlapOut], dependencies=[Depends(visible_test)]
)
async def overlaps(
    test_id: uuid.UUID, session: DbSession, principal: ViewTests
) -> list[OverlapOut]:
    """Пересечения с идущими тестами (T8): предупреждение, не запрет."""
    found = await service.find_overlaps(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [
        OverlapOut(
            test_id=overlap.test_id,
            name=overlap.name,
            status=TestStatus(overlap.status),
            reasons=[reason.value for reason in overlap.reasons],
            level=overlap.level.value,
        )
        for overlap in found
    ]


@router.get(
    "/{test_id}/similar", response_model=list[SimilarOut], dependencies=[Depends(visible_test)]
)
async def similar(test_id: uuid.UUID, session: DbSession, principal: ViewTests) -> list[SimilarOut]:
    """Похожие прошлые тесты (H2–H4). Их числа в план переносит человек."""
    found = await service.similar_tests(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [
        SimilarOut(
            test_id=item.test.id,
            code=item.test.code,
            name=item.test.name,
            status=TestStatus(item.test.status),
            change=item.test.change,
            hypothesis=item.test.hypothesis,
            same_metric=item.same_metric,
            same_team=item.same_team,
            expected_effect=item.expected_effect,
            plan_version=item.plan_number,
        )
        for item in found
    ]


def _draft(payload: TestIn) -> service.TestDraft:
    return service.TestDraft(
        name=payload.name,
        team_id=payload.team_id,
        change=payload.change,
        hypothesis=payload.hypothesis,
        audience=payload.audience,
        platform=payload.platform,
        planned_start=payload.planned_start,
        primary_metric_id=payload.primary_metric_id,
    )
