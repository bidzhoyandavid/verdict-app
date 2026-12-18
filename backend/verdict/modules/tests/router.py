"""API тестов и плана: /api/v1/tests/* (S6, S7, S8).

Компания — из сессии, никогда из запроса. Права — из матрицы раздела 16
зависимостью; «автор» проверяет сервис, потому что это свойство теста.

К модели и к хранилищу клиента api не ходит: чат ставит задачу воркеру
(`assistant/router.py`), а запрос базовых значений выполняет его инструмент.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from verdict.modules.analysis import power
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.org import service as org
from verdict.modules.org.deps import requires
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import Permission
from verdict.modules.tests import service
from verdict.modules.tests.models import COLUMN_OF, BoardColumn, Test, TestPlanVersion, TestStatus
from verdict.modules.tests.schemas import (
    BacklogIn,
    BoardOut,
    CardOut,
    ColumnOut,
    OverlapOut,
    PlanIn,
    PlanVersionOut,
    SimilarOut,
    TestIn,
    TestOut,
)

router = APIRouter(prefix="/tests", tags=["tests"])

# «Создавать тесты, вести дизайн» и «Смотреть тесты» — все три роли (раздел 16).
ManageTests = Annotated[Principal, Depends(requires(Permission.MANAGE_TESTS))]
ViewTests = Annotated[Principal, Depends(requires(Permission.VIEW_TESTS))]


async def _visible_team_ids(
    session: DbSession, principal: Principal, *, team_id: uuid.UUID | None
) -> list[uuid.UUID] | None:
    """Какие команды видно: владелец — все, остальные — свои (раздел 16).

    `None` означает «без фильтра»: так же, как в `service.list_tests`.
    """
    if team_id is not None:
        return [team_id]
    if Role(principal.user.role) is Role.OWNER:
        return None
    return await org.team_ids_of(
        session, company_id=principal.user.company_id, user_id=principal.user.id
    )


def _card(test: Test) -> CardOut:
    return CardOut(
        id=test.id,
        name=test.name,
        status=TestStatus(test.status),
        column=service.column_of(test),
        team_id=test.team_id,
        author_id=test.author_id,
        reviewer_id=test.reviewer_id,
        primary_metric_id=test.primary_metric_id,
        platform=test.platform,
        planned_start=test.planned_start,
        waiting_days=service.waiting_days(test),
        status_changed_at=test.status_changed_at,
    )


def _plan_out(version: TestPlanVersion) -> PlanVersionOut:
    return PlanVersionOut(
        id=version.id,
        number=version.number,
        plan=dict(version.plan or {}),
        estimate=dict(version.estimate or {}),
        answers=dict(version.answers or {}),
        metric_version_id=version.metric_version_id,
        example_version_id=version.example_version_id,
        baseline_run_id=version.baseline_run_id,
        created_by=version.created_by,
        created_at=version.created_at,
        frozen_at=version.frozen_at,
    )


async def _test_out(session: DbSession, principal: Principal, test: Test) -> TestOut:
    company_id = principal.user.company_id
    latest = await service.latest_plan_version(session, company_id=company_id, test_id=test.id)
    versions = await service.list_plan_versions(session, company_id=company_id, test_id=test.id)
    return TestOut(
        id=test.id,
        name=test.name,
        status=TestStatus(test.status),
        column=service.column_of(test),
        team_id=test.team_id,
        change=test.change,
        hypothesis=test.hypothesis,
        audience=test.audience,
        platform=test.platform,
        planned_start=test.planned_start,
        primary_metric_id=test.primary_metric_id,
        author_id=test.author_id,
        reviewer_id=test.reviewer_id,
        waiting_days=service.waiting_days(test),
        # Правит автор и только пока тест в дизайне или бэклоге: остальные
        # смотрят (S8). Фронт по этому полю прячет поля формы, а не по роли.
        can_edit=(
            test.author_id == principal.user.id
            and TestStatus(test.status) in service.DESIGN_STATUSES | {TestStatus.BACKLOG}
        ),
        missing_answers=service.missing_answers(latest),
        plan=_plan_out(latest) if latest else None,
        plan_versions=len(versions),
    )


@router.get("", response_model=BoardOut)
async def board(
    session: DbSession, principal: ViewTests, team_id: uuid.UUID | None = None, mine: bool = False
) -> BoardOut:
    """Канбан (S6): семь колонок со счётчиками, карточки внутри."""
    team_ids = await _visible_team_ids(session, principal, team_id=team_id)
    tests = await service.list_tests(
        session, company_id=principal.user.company_id, team_ids=team_ids
    )
    if mine:
        tests = [test for test in tests if test.author_id == principal.user.id]

    by_column: dict[BoardColumn, list[CardOut]] = {column: [] for column in BoardColumn}
    for test in tests:
        by_column[COLUMN_OF[TestStatus(test.status)]].append(_card(test))
    return BoardOut(
        columns=[
            ColumnOut(column=column, count=len(cards), tests=cards)
            for column, cards in by_column.items()
        ]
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
    return await _test_out(session, principal, test)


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
    return await _test_out(session, principal, test)


@router.get("/{test_id}", response_model=TestOut)
async def get_test(test_id: uuid.UUID, session: DbSession, principal: ViewTests) -> TestOut:
    test = await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    return await _test_out(session, principal, test)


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
    return await _test_out(session, principal, test)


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
    return await _test_out(session, principal, test)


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
    return await _test_out(session, principal, test)


@router.get("/{test_id}/plan/versions", response_model=list[PlanVersionOut])
async def plan_versions(
    test_id: uuid.UUID, session: DbSession, principal: ViewTests
) -> list[PlanVersionOut]:
    """История плана (H1): сверху последняя версия, как на экране (S8)."""
    await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    versions = await service.list_plan_versions(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [_plan_out(version) for version in versions]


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
        estimate = await _recompute(session, company_id=company_id, version=version)
        if estimate is not None:
            version.estimate = estimate
    await session.commit()
    return await _test_out(session, principal, test)


@router.get("/{test_id}/overlaps", response_model=list[OverlapOut])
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


@router.get("/{test_id}/similar", response_model=list[SimilarOut])
async def similar(test_id: uuid.UUID, session: DbSession, principal: ViewTests) -> list[SimilarOut]:
    """Похожие прошлые тесты (H2–H4). Их числа в план переносит человек."""
    found = await service.similar_tests(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [
        SimilarOut(
            test_id=item.test.id,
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


async def _recompute(
    session: DbSession, *, company_id: uuid.UUID, version: TestPlanVersion
) -> dict[str, object] | None:
    """Предрасчёт по плану, если в нём уже есть базовое значение и эффект.

    Нет их — предрасчёта нет: пустые числа честнее выдуманных, а экран в этом
    состоянии показывает «нужно базовое значение» (S8).
    """
    plan = version.plan or {}
    answers = version.answers or {}
    baseline_value = plan.get("baseline_value")
    effect = plan.get("expected_effect", answers.get("expected_effect"))
    if baseline_value is None or effect is None:
        return None

    estimate = await service.estimate_for_test(
        session,
        company_id=company_id,
        test_id=version.test_id,
        baseline=power.Baseline(
            value=float(baseline_value),
            std=_float_or_none(plan.get("baseline_std")),
            units_per_day=_float_or_none(plan.get("units_per_day")),
        ),
        effect=float(effect),
        design=power.Design(
            variants=int(plan.get("variants") or answers.get("variants") or 2),
            shares=tuple(float(share) for share in plan.get("shares", []) or ()),
        ),
    )
    return {
        "metric_type": estimate.metric_type,
        "baseline": estimate.baseline,
        "mde_absolute": estimate.mde_absolute,
        "mde_relative": estimate.mde_relative,
        "alpha": estimate.alpha,
        "power": estimate.power,
        "comparisons": estimate.comparisons,
        "alpha_per_comparison": estimate.alpha_per_comparison,
        "sample_per_group": estimate.sample_per_group,
        "sample_total": estimate.sample_total,
        "days": estimate.days,
        "units_per_day": estimate.units_per_day,
        "shares": list(estimate.shares),
    }


def _float_or_none(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
