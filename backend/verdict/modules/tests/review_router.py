"""API проверки дизайна: /api/v1/tests/{id}/review, /submit, /baseline (S8b, S9, S9b).

Два рубежа прав. Роль — зависимостью из матрицы раздела 16; «автор»,
«одобряющий команды» и «взявший проверку» — сервисом, потому что это отношение
к тесту. Видимость теста проверяется раньше обоих: на весь роутер сразу.

После commit каждое действие ставит в очередь свои письма (S15).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from verdict.core.errors import ConflictError, RequestLocale, error_text
from verdict.modules.auth.deps import AppSettings, DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission
from verdict.modules.tests import assignments, baseline, plan_diff, review, service, tasks
from verdict.modules.tests.deps import ViewTests, VisibleTest, commit_and_notify, visible_test
from verdict.modules.tests.models import Approval
from verdict.modules.tests.router import ManageTests, test_out
from verdict.modules.tests.schemas import (
    ApprovalOut,
    ApproveIn,
    AssignmentCheckOut,
    AttentionOut,
    BaselineApplyIn,
    BaselineIn,
    BaselineRunOut,
    BaselineSaveIn,
    ChangeOut,
    PlanEditOut,
    ReturnIn,
    ReviewEditIn,
    ReviewerOut,
    ReviewOut,
    SavedExampleOut,
    SubmitIn,
    TestOut,
    VariantCountOut,
)
from verdict.modules.warehouse import template
from verdict.modules.warehouse.models import QueryRun, QueryStatus

router = APIRouter(prefix="/tests/{test_id}", tags=["review"], dependencies=[Depends(visible_test)])

ReviewTests = Annotated[Principal, Depends(requires(Permission.REVIEW_TESTS))]
ConfirmCost = Annotated[Principal, Depends(requires(Permission.CONFIRM_QUERY_COST))]


# --- отправка (S8b) -----------------------------------------------------------------------


@router.post("/submit", response_model=TestOut)
async def submit(
    test_id: uuid.UUID, payload: SubmitIn, session: DbSession, principal: ManageTests
) -> TestOut:
    """«Отправить аналитику»: план замораживается, тест уходит в пул или человеку."""
    test = await review.submit(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        reviewer_id=payload.reviewer_id,
        comment=payload.comment,
    )
    await commit_and_notify(session)
    return await test_out(session, principal, test)


@router.post("/withdraw", response_model=TestOut)
async def withdraw(test_id: uuid.UUID, session: DbSession, principal: ManageTests) -> TestOut:
    """«Отозвать с проверки»: пока никто не взял."""
    test = await review.withdraw(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
    )
    await commit_and_notify(session)
    return await test_out(session, principal, test)


# --- проверка (S9, S9b) -------------------------------------------------------------------


@router.get("/review", response_model=ReviewOut)
async def get_review(test: VisibleTest, session: DbSession, principal: ViewTests) -> ReviewOut:
    """Всё для S8b и S9, кроме самого плана: кто проверяет, риски, прошлые решения."""
    company_id = principal.user.company_id
    standing = await review.standing(session, test=test, actor_id=principal.user.id)
    attention = await review.find_attention(session, company_id=company_id, test_id=test.id)
    approvals = await review.list_approvals(session, company_id=company_id, test_id=test.id)
    return ReviewOut(
        reviewer_id=test.reviewer_id,
        taken_at=test.review_taken_at,
        comment=test.review_comment,
        reviewers=[
            ReviewerOut(user_id=user_id, open_reviews=count)
            for user_id, count in standing.workload.items()
        ],
        fixed_reviewer_id=standing.fixed_reviewer_id,
        can_take=standing.can_take,
        can_decide=standing.can_decide,
        attention=[
            AttentionOut(code=item.code.value, level=item.level.value, details=item.details)
            for item in attention
        ],
        approvals=[_approval_out(approval) for approval in approvals],
    )


@router.post("/review/take", response_model=TestOut)
async def take(test_id: uuid.UUID, session: DbSession, principal: ReviewTests) -> TestOut:
    """«Взять в работу»: закрепляется первый нажавший (15.4)."""
    test = await review.take(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
    )
    await commit_and_notify(session)
    return await test_out(session, principal, test)


@router.patch("/review/plan", response_model=PlanEditOut)
async def edit_plan(
    test_id: uuid.UUID, payload: ReviewEditIn, session: DbSession, principal: ReviewTests
) -> PlanEditOut:
    """Правка аналитика (S9b-3) или принятое предложение ассистента (R3)."""
    _, changes = await review.edit_plan(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        version_id=payload.version_id,
        fields=payload.fields,
        answers=payload.answers,
    )
    return await _edited(session, principal, test_id, changes)


@router.post("/review/approve", response_model=ApprovalOut)
async def approve(
    test_id: uuid.UUID, payload: ApproveIn, session: DbSession, principal: ReviewTests
) -> ApprovalOut:
    """«Одобрить дизайн» (S9b-1): подпись под версией, которая была на экране."""
    approval = await review.approve(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        version_id=payload.version_id,
        comment=payload.comment,
    )
    await commit_and_notify(session)
    return _approval_out(approval)


@router.post("/review/return", response_model=ApprovalOut)
async def send_back(
    test_id: uuid.UUID, payload: ReturnIn, session: DbSession, principal: ReviewTests
) -> ApprovalOut:
    """«Вернуть с комментарием» (S9b-2)."""
    approval = await review.send_back(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        version_id=payload.version_id,
        comment=payload.comment,
        field_refs=payload.field_refs,
    )
    await commit_and_notify(session)
    return _approval_out(approval)


@router.get("/plan/changes", response_model=list[ChangeOut])
async def plan_changes(
    test_id: uuid.UUID,
    number: int,
    session: DbSession,
    principal: ViewTests,
    against: int | None = None,
) -> list[ChangeOut]:
    """«Было — стало» двух версий плана (S9b-3, H1); без `against` — с предыдущей."""
    changes = await service.plan_changes(
        session,
        company_id=principal.user.company_id,
        test_id=test_id,
        number=number,
        against=against,
    )
    return [change_out(change) for change in changes]


# --- SQL базовых значений (R4) ------------------------------------------------------------


@router.post("/baseline", response_model=BaselineRunOut, status_code=status.HTTP_202_ACCEPTED)
async def start_baseline(
    test_id: uuid.UUID,
    payload: BaselineIn,
    session: DbSession,
    principal: ReviewTests,
    settings: AppSettings,
    locale: RequestLocale,
) -> BaselineRunOut:
    """«Изменить SQL»: разбор и оценка. Выполняет воркер, дороже лимита — после решения."""
    verdict = await baseline.start(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        sql=payload.sql,
        settings=settings,
        start_at=payload.start,
        end_at=payload.end,
        exposure=payload.exposure,
        experiment=payload.experiment,
    )
    await session.commit()
    if verdict.may_run and verdict.run.status == QueryStatus.ESTIMATED:
        await tasks.baseline_later(verdict.run.id)
    return _run_out(verdict.run, locale=locale)


@router.get("/baseline", response_model=list[BaselineRunOut])
async def list_baselines(
    test_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    locale: RequestLocale,
) -> list[BaselineRunOut]:
    """Запросы аналитика по этому тесту, сверху последний: экран переживает перезагрузку."""
    runs = await baseline.list_runs(session, company_id=principal.user.company_id, test_id=test_id)
    return [_run_out(run, locale=locale) for run in runs]


@router.get("/baseline/{run_id}", response_model=BaselineRunOut)
async def get_baseline(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    locale: RequestLocale,
) -> BaselineRunOut:
    """«Показать запрос» (S8) и ход выполнения. Строк ответа здесь нет, только агрегаты."""
    run = await baseline.get_run(
        session, company_id=principal.user.company_id, test_id=test_id, run_id=run_id
    )
    return _run_out(run, locale=locale)


@router.post("/baseline/{run_id}/confirm", response_model=BaselineRunOut)
async def confirm_baseline(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
    locale: RequestLocale,
) -> BaselineRunOut:
    """«Подтверждаю» для запроса выше лимита (15.1): в очередь — только после этого."""
    run = await baseline.confirm(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    await tasks.baseline_later(run.id)
    return _run_out(run, locale=locale)


@router.post("/baseline/{run_id}/refuse", response_model=BaselineRunOut)
async def refuse_baseline(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
    locale: RequestLocale,
) -> BaselineRunOut:
    run = await baseline.refuse(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    return _run_out(run, locale=locale)


@router.post("/baseline/{run_id}/apply", response_model=PlanEditOut)
async def apply_baseline(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: BaselineApplyIn,
    session: DbSession,
    principal: ReviewTests,
) -> PlanEditOut:
    """Перенести числа запроса в план: новая версия со ссылкой на запрос."""
    _, changes = await baseline.apply(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        version_id=payload.version_id,
        run_id=run_id,
    )
    return await _edited(session, principal, test_id, changes)


@router.post(
    "/baseline/{run_id}/save",
    response_model=SavedExampleOut,
    status_code=status.HTTP_201_CREATED,
)
async def save_baseline(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: BaselineSaveIn,
    session: DbSession,
    principal: ReviewTests,
) -> SavedExampleOut:
    """«Сохранить в библиотеку как пример» (M4): попадает в «предложенные»."""
    example = await baseline.save_example(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
        title=payload.title,
        when_to_use=payload.when_to_use,
    )
    await session.commit()
    return SavedExampleOut(example_id=example.id, status=example.status)


# --- ответы -------------------------------------------------------------------------------


async def _edited(
    session: DbSession, principal: Principal, test_id: uuid.UUID, changes: list[plan_diff.Change]
) -> PlanEditOut:
    await commit_and_notify(session)
    test = await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    return PlanEditOut(
        test=await test_out(session, principal, test),
        changes=[change_out(change) for change in changes],
    )


def change_out(change: plan_diff.Change) -> ChangeOut:
    return ChangeOut(
        group=change.group.value, field=change.field, before=change.before, after=change.after
    )


def _approval_out(approval: Approval) -> ApprovalOut:
    return ApprovalOut(
        id=approval.id,
        kind=approval.kind,
        decision=approval.decision,
        reviewer_id=approval.reviewer_id,
        plan_version_id=approval.plan_version_id,
        comment=approval.comment,
        field_refs=list(approval.field_refs),
        created_at=approval.created_at,
    )


# --- Проверка назначений (этап 7) -----------------------------------------------------


@router.post(
    "/assignment-checks",
    response_model=AssignmentCheckOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_assignment_check(
    test_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    settings: AppSettings,
    locale: RequestLocale,
) -> AssignmentCheckOut:
    """«Проверить назначения»: запрос по полям последней версии плана. Выполняет воркер."""
    verdict = await assignments.start(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        settings=settings,
    )
    await session.commit()
    if verdict.may_run and verdict.run.status == QueryStatus.ESTIMATED:
        await tasks.assignment_check_later(verdict.run.id)
    return _check_out(verdict.run, locale=locale)


@router.get("/assignment-checks", response_model=list[AssignmentCheckOut])
async def list_assignment_checks(
    test_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    locale: RequestLocale,
) -> list[AssignmentCheckOut]:
    runs = await assignments.list_runs(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [_check_out(run, locale=locale) for run in runs]


@router.get("/assignment-checks/{run_id}", response_model=AssignmentCheckOut)
async def get_assignment_check(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    session: DbSession,
    principal: ViewTests,
    locale: RequestLocale,
) -> AssignmentCheckOut:
    run = await assignments.get_run(
        session, company_id=principal.user.company_id, test_id=test_id, run_id=run_id
    )
    return _check_out(run, locale=locale)


@router.post("/assignment-checks/{run_id}/confirm", response_model=AssignmentCheckOut)
async def confirm_assignment_check(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
    locale: RequestLocale,
) -> AssignmentCheckOut:
    """«Подтверждаю» для проверки выше лимита (15.1)."""
    run = await assignments.confirm(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    await tasks.assignment_check_later(run.id)
    return _check_out(run, locale=locale)


@router.post("/assignment-checks/{run_id}/refuse", response_model=AssignmentCheckOut)
async def refuse_assignment_check(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
    locale: RequestLocale,
) -> AssignmentCheckOut:
    run = await assignments.refuse(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    return _check_out(run, locale=locale)


def _check_out(run: QueryRun, *, locale: str) -> AssignmentCheckOut:
    found = run.result_aggregates or {}
    return AssignmentCheckOut(
        id=run.id,
        status=QueryStatus(run.status),
        sql=run.sql_template or run.sql,
        estimate_rows=run.estimate_rows,
        estimate_bytes=run.estimate_bytes,
        over_limit=run.over_limit,
        variants=[VariantCountOut.model_validate(item) for item in found.get("variants", [])],
        units=found.get("units"),
        crossed=found.get("crossed"),
        segments=found.get("segments", {}),
        first_at=found.get("first_at"),
        last_at=found.get("last_at"),
        findings=found.get("findings", []),
        error_code=run.error_code,
        error_message=error_text(run.error_code, locale),
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


def _run_out(run: QueryRun, *, locale: str) -> BaselineRunOut:
    done = run.status == QueryStatus.DONE
    try:
        fields = baseline.plan_fields(run) if done else None
    except ConflictError:
        # Запрос выполнен, но в план не годится: экран не покажет «Применить».
        fields = None
    return BaselineRunOut(
        id=run.id,
        status=QueryStatus(run.status),
        source=run.source,
        sql=run.sql_template or run.sql,
        params=template.decode(run.params),
        estimate_rows=run.estimate_rows,
        estimate_bytes=run.estimate_bytes,
        estimate_cost=run.estimate_cost,
        over_limit=run.over_limit,
        result_rows=run.result_rows,
        result_aggregates=run.result_aggregates or {},
        plan_fields=fields,
        elapsed_ms=run.elapsed_ms,
        error_code=run.error_code,
        error_message=error_text(run.error_code, locale),
        created_at=run.created_at,
        finished_at=run.finished_at,
    )
