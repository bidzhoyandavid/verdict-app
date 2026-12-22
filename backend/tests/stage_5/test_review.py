"""Проверка дизайна: отправка, закрепление, решения аналитика (T11, R5–R7, 15.2, 15.4)."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from verdict.core.errors import ConflictError, ForbiddenError, NotFoundError
from verdict.core.ids import new_id
from verdict.modules.audit.models import AuditLog
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft, SqlDraft
from verdict.modules.org import service as org
from verdict.modules.org.models import Locale, Role, UserStatus
from verdict.modules.tests import models, repo, review
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import ApprovalDecision, ApprovalKind
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.tests.service import PlanDraft
from verdict.modules.tests.service import TestDraft as NewTest

pytestmark = pytest.mark.stage_5

ANSWERS = {
    "expected_effect": 0.05,
    "randomization_unit": "user",
    "guardrails": "нет",
    "exclusions": "нет",
    "variants": 2,
}
ESTIMATE = {"sample_total": 10_000, "days": 14}


@dataclass
class Scene:
    """Команда с двумя одобряющими и тест продакта, готовый к отправке."""

    company_id: uuid.UUID
    owner_id: uuid.UUID
    product_id: uuid.UUID
    first_id: uuid.UUID
    second_id: uuid.UUID
    team_id: uuid.UUID
    metric_id: uuid.UUID
    test_id: uuid.UUID


async def add_member(
    db: AsyncSession, company_id: uuid.UUID, owner_id: uuid.UUID, role: Role
) -> uuid.UUID:
    invited = await org.invite_members(
        db,
        company_id=company_id,
        emails=[f"{role.value}-{uuid.uuid4().hex[-10:]}@example.com"],
        role=role,
        team_ids=[],
        locale=Locale.RU,
        actor_id=owner_id,
    )
    invited[0].status = UserStatus.ACTIVE
    await db.flush()
    return invited[0].id


async def add_test(db: AsyncSession, scene: Scene, author_id: uuid.UUID) -> uuid.UUID:
    test = await tests.create_test(
        db,
        company_id=scene.company_id,
        actor_id=author_id,
        draft=NewTest(
            name=f"Кнопка {uuid.uuid4().hex[-8:]}",
            team_id=scene.team_id,
            change="Кнопка оплаты становится зелёной",
            hypothesis="Зелёная заметнее",
            primary_metric_id=scene.metric_id,
        ),
        status=Status.DESIGN,
    )
    await tests.add_plan_version(
        db,
        company_id=scene.company_id,
        actor_id=author_id,
        test_id=test.id,
        draft=PlanDraft(plan={"variants": 2}, estimate=ESTIMATE, answers=ANSWERS),
    )
    return test.id


async def build_scene(db: AsyncSession) -> Scene:
    suffix = new_id().hex[-12:]
    created = await org.create_company(
        db, name=f"Review {suffix}", owner_email=f"owner-{suffix}@example.com", owner_name="Owner"
    )
    await db.flush()
    company_id, owner_id = created.company.id, created.owner.id
    product_id = await add_member(db, company_id, owner_id, Role.PRODUCT)
    first_id = await add_member(db, company_id, owner_id, Role.ANALYST)
    second_id = await add_member(db, company_id, owner_id, Role.ANALYST)
    team = await org.create_team(
        db,
        company_id=company_id,
        name=f"Рост {suffix}",
        description="",
        approver_ids=[first_id, second_id],
        actor_id=owner_id,
    )
    await org.set_team_members(
        db,
        company_id=company_id,
        team_id=team.id,
        user_ids=[product_id, first_id, second_id],
        actor_id=owner_id,
    )
    metric = await catalog.create_metric(
        db,
        company_id=company_id,
        actor_id=first_id,
        draft=MetricDraft(
            name=f"Конверсия {suffix}",
            unit=MetricUnit.USER,
            metric_type=MetricType.PROPORTION,
            direction=MetricDirection.UP,
            definition="Доля с заказом",
        ),
    )
    scene = Scene(
        company_id=company_id,
        owner_id=owner_id,
        product_id=product_id,
        first_id=first_id,
        second_id=second_id,
        team_id=team.id,
        metric_id=metric.id,
        test_id=uuid.UUID(int=0),
    )
    scene.test_id = await add_test(db, scene, product_id)
    await db.commit()
    return scene


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    return await build_scene(db)


async def add_sql(db: AsyncSession, scene: Scene, sql: str, *, verified: bool) -> uuid.UUID:
    """Версия SQL метрики. Подпись ставится напрямую: её путь проверяет этап 3."""
    version = await catalog.add_metric_version(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        metric_id=scene.metric_id,
        draft=SqlDraft(sql=sql, dialect="postgres"),
    )
    if verified:
        version.verified_by = scene.first_id
        version.verified_at = datetime.now(UTC)
    await db.commit()
    return version.id


async def submit(
    db: AsyncSession, scene: Scene, reviewer_id: uuid.UUID | None = None
) -> models.Test:
    test = await review.submit(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        reviewer_id=reviewer_id,
    )
    await db.commit()
    return test


async def take(db: AsyncSession, scene: Scene, actor_id: uuid.UUID) -> models.Test:
    test = await review.take(
        db, company_id=scene.company_id, actor_id=actor_id, test_id=scene.test_id
    )
    await db.commit()
    return test


async def latest(db: AsyncSession, scene: Scene) -> models.TestPlanVersion:
    version = await tests.latest_plan_version(
        db, company_id=scene.company_id, test_id=scene.test_id
    )
    assert version is not None
    return version


async def approve(db: AsyncSession, scene: Scene, actor_id: uuid.UUID) -> models.Approval:
    version = await latest(db, scene)
    approval = await review.approve(
        db,
        company_id=scene.company_id,
        actor_id=actor_id,
        test_id=scene.test_id,
        version_id=version.id,
    )
    await db.commit()
    return approval


async def send_back(
    db: AsyncSession,
    scene: Scene,
    actor_id: uuid.UUID,
    *,
    comment: str = "Эффект завышен",
    field_refs: tuple[str, ...] = ("expected_effect",),
) -> models.Approval:
    version = await latest(db, scene)
    approval = await review.send_back(
        db,
        company_id=scene.company_id,
        actor_id=actor_id,
        test_id=scene.test_id,
        version_id=version.id,
        comment=comment,
        field_refs=field_refs,
    )
    await db.commit()
    return approval


# --- отправка (S8b) ---------------------------------------------------------------------


async def test_submit_freezes_the_plan_and_goes_to_the_pool(db: AsyncSession, scene: Scene) -> None:
    sql_id = await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=False)

    test = await submit(db, scene)

    assert test.status == Status.DESIGN_REVIEW
    assert test.reviewer_id is None
    version = await latest(db, scene)
    assert version.number == 1
    assert version.frozen_at is not None
    assert version.metric_version_id == sql_id


async def test_submit_needs_answers_and_estimate(db: AsyncSession, scene: Scene) -> None:
    await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={},
        answers={"exclusions": ""},
    )
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await submit(db, scene)

    assert failure.value.code == "review_not_ready"
    assert failure.value.details == {"missing_answers": ["exclusions"], "estimate": False}


async def test_only_the_author_submits(db: AsyncSession, scene: Scene) -> None:
    with pytest.raises(ForbiddenError) as failure:
        await review.submit(
            db, company_id=scene.company_id, actor_id=scene.first_id, test_id=scene.test_id
        )
    assert failure.value.code == "test_not_author"


async def test_submit_to_a_person_outside_the_pool_is_refused(
    db: AsyncSession, scene: Scene
) -> None:
    with pytest.raises(ConflictError) as failure:
        await submit(db, scene, reviewer_id=scene.owner_id)
    assert failure.value.code == "reviewer_not_eligible"


async def test_submit_needs_someone_besides_the_author(db: AsyncSession, scene: Scene) -> None:
    """Единственный одобряющий — сам автор: проверять некому."""
    await org.update_team(
        db,
        company_id=scene.company_id,
        team_id=scene.team_id,
        name=None,
        description=None,
        approver_ids=[scene.first_id],
        actor_id=scene.owner_id,
    )
    scene.test_id = await add_test(db, scene, scene.first_id)
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await review.submit(
            db, company_id=scene.company_id, actor_id=scene.first_id, test_id=scene.test_id
        )
    assert failure.value.code == "no_reviewers"


async def test_plan_is_closed_for_the_author_during_review(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)

    with pytest.raises(ConflictError) as failure:
        await tests.update_plan_fields(
            db,
            company_id=scene.company_id,
            actor_id=scene.product_id,
            test_id=scene.test_id,
            fields={"variants": 3},
        )
    assert failure.value.code == "test_not_in_design"


# --- закрепление и отзыв (15.4) ---------------------------------------------------------


async def test_first_to_take_is_assigned(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    test = await take(db, scene, scene.first_id)
    assert test.reviewer_id == scene.first_id
    taken_at = test.review_taken_at
    assert taken_at is not None

    # Второе нажатие тем же человеком ничего не меняет.
    assert (await take(db, scene, scene.first_id)).review_taken_at == taken_at
    with pytest.raises(ConflictError) as failure:
        await take(db, scene, scene.second_id)
    assert failure.value.code == "review_taken"


async def test_two_analysts_taking_at_once_leave_one(engine: AsyncEngine) -> None:
    """Настоящая гонка: два соединения, поэтому данные фиксируются по-настоящему."""
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        scene = await build_scene(session)
        await submit(session, scene)

    async def attempt(actor_id: uuid.UUID) -> str:
        async with factory() as session:
            try:
                await take(session, scene, actor_id)
            except ConflictError as error:
                return error.code
            return "taken"

    results = await asyncio.gather(attempt(scene.first_id), attempt(scene.second_id))

    assert sorted(results) == ["review_taken", "taken"]
    winner = scene.first_id if results[0] == "taken" else scene.second_id
    async with factory() as session:
        test = await tests.get_test(session, company_id=scene.company_id, test_id=scene.test_id)
        assert test.reviewer_id == winner


async def test_long_edit_does_not_hang_the_submit(engine: AsyncEngine) -> None:
    """Шаг агента держит план минутами: человек получает отказ, а не зависание."""
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        scene = await build_scene(session)

    async with factory() as agent, factory() as human:
        await tests.update_plan_fields(
            agent,
            company_id=scene.company_id,
            actor_id=scene.product_id,
            test_id=scene.test_id,
            fields={"variants": 3},
        )
        with pytest.raises(ConflictError) as failure:
            await submit(human, scene)
        assert failure.value.code == "test_busy"
        await agent.rollback()


async def test_chosen_analyst_is_not_yet_the_one_who_took(db: AsyncSession, scene: Scene) -> None:
    test = await submit(db, scene, reviewer_id=scene.first_id)
    assert (test.reviewer_id, test.review_taken_at) == (scene.first_id, None)

    with pytest.raises(ConflictError) as failure:
        await take(db, scene, scene.second_id)
    assert failure.value.code == "review_assigned"
    with pytest.raises(ConflictError) as failure:
        await approve(db, scene, scene.first_id)
    assert failure.value.code == "review_not_taken"


async def test_review_of_a_gone_analyst_can_be_taken_over(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await org.update_team(
        db,
        company_id=scene.company_id,
        team_id=scene.team_id,
        name=None,
        description=None,
        approver_ids=[scene.second_id],
        actor_id=scene.owner_id,
    )
    await db.commit()

    with pytest.raises(ForbiddenError):
        await approve(db, scene, scene.first_id)
    assert (await take(db, scene, scene.second_id)).reviewer_id == scene.second_id


async def test_withdraw_works_until_someone_takes(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene, reviewer_id=scene.first_id)
    test = await review.withdraw(
        db, company_id=scene.company_id, actor_id=scene.product_id, test_id=scene.test_id
    )
    await db.commit()
    assert (test.status, test.reviewer_id) == (Status.DESIGN, None)

    await submit(db, scene)
    await take(db, scene, scene.second_id)
    with pytest.raises(ConflictError) as failure:
        await review.withdraw(
            db, company_id=scene.company_id, actor_id=scene.product_id, test_id=scene.test_id
        )
    assert failure.value.code == "review_taken"


# --- решение (S9b) ----------------------------------------------------------------------


async def test_author_cannot_review_even_as_an_approver(db: AsyncSession, scene: Scene) -> None:
    scene.test_id = await add_test(db, scene, scene.first_id)
    await review.submit(
        db, company_id=scene.company_id, actor_id=scene.first_id, test_id=scene.test_id
    )
    await db.commit()

    with pytest.raises(ForbiddenError) as failure:
        await take(db, scene, scene.first_id)
    assert failure.value.code == "own_test_review"


async def test_database_refuses_the_author_signature(db: AsyncSession, scene: Scene) -> None:
    version = await latest(db, scene)
    db.add(
        models.Approval(
            test_id=scene.test_id,
            company_id=scene.company_id,
            plan_version_id=version.id,
            reviewer_id=scene.product_id,
            kind=ApprovalKind.DESIGN,
            decision=ApprovalDecision.APPROVED,
        )
    )
    with pytest.raises(DBAPIError, match="cannot review their own test"):
        await db.flush()


async def test_database_refuses_a_version_of_another_test(db: AsyncSession, scene: Scene) -> None:
    version = await latest(db, scene)
    other_id = await add_test(db, scene, scene.product_id)
    db.add(
        models.Approval(
            test_id=other_id,
            company_id=scene.company_id,
            plan_version_id=version.id,
            reviewer_id=scene.first_id,
            kind=ApprovalKind.DESIGN,
            decision=ApprovalDecision.APPROVED,
        )
    )
    with pytest.raises(IntegrityError, match="fk_approval_plan_version"):
        await db.flush()


async def test_outsider_cannot_take(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    with pytest.raises(ForbiddenError) as failure:
        await take(db, scene, scene.owner_id)
    assert failure.value.code == "not_team_approver"


async def test_approval_signs_the_frozen_version(db: AsyncSession, scene: Scene) -> None:
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)

    approval = await approve(db, scene, scene.first_id)

    version = await latest(db, scene)
    assert approval.plan_version_id == version.id
    assert version.number == 1
    test = await tests.get_test(db, company_id=scene.company_id, test_id=scene.test_id)
    assert test.status == Status.APPROVED
    actions = (
        await db.scalars(select(AuditLog.action).where(AuditLog.company_id == scene.company_id))
    ).all()
    assert {"test.review.take", "test.design.approved", "test.plan.freeze"} <= set(actions)


@pytest.mark.parametrize("has_sql", [False, True])
async def test_approval_needs_verified_metric_sql(
    db: AsyncSession, scene: Scene, has_sql: bool
) -> None:
    if has_sql:
        await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=False)
    await submit(db, scene)
    await take(db, scene, scene.first_id)

    with pytest.raises(ConflictError) as failure:
        await approve(db, scene, scene.first_id)
    assert failure.value.code == "metric_sql_not_verified"


async def test_sql_signed_during_review_lands_in_a_new_version(
    db: AsyncSession, scene: Scene
) -> None:
    """Замороженный план не переписывают: новый SQL метрики — следующая версия."""
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    submitted = await latest(db, scene)
    sql_id = await add_sql(db, scene, "select 2 as unit_id, 1 as value", verified=True)

    approval = await approve(db, scene, scene.first_id)

    signed = await latest(db, scene)
    assert (submitted.number, submitted.metric_version_id) == (1, None)
    assert (signed.number, signed.metric_version_id) == (2, sql_id)
    assert signed.frozen_at is not None
    assert (signed.plan, signed.estimate) == (submitted.plan, submitted.estimate)
    assert approval.plan_version_id == signed.id


async def test_stale_version_cannot_be_signed(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    with pytest.raises(ConflictError) as failure:
        await review.approve(
            db,
            company_id=scene.company_id,
            actor_id=scene.first_id,
            test_id=scene.test_id,
            version_id=uuid.uuid4(),
        )
    assert failure.value.code == "plan_version_stale"


@pytest.mark.parametrize(
    ("comment", "field_refs", "code"),
    [
        ("   ", (), "return_comment_required"),
        ("Исправьте", ("expected_efect",), "field_ref_unknown"),
    ],
)
async def test_return_needs_a_comment_and_known_fields(
    db: AsyncSession, scene: Scene, comment: str, field_refs: tuple[str, ...], code: str
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    with pytest.raises(ConflictError) as failure:
        await send_back(db, scene, scene.first_id, comment=comment, field_refs=field_refs)
    assert failure.value.code == code


async def test_returned_test_goes_back_to_the_same_analyst(db: AsyncSession, scene: Scene) -> None:
    """Основной круг этапа: возврат, правка, тот же аналитик, одобрение."""
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    returned = await send_back(db, scene, scene.first_id)
    assert returned.field_refs == ["expected_effect"]

    await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={},
        answers={"expected_effect": 0.02},
        estimate=ESTIMATE,
    )
    with pytest.raises(ConflictError) as failure:
        await submit(db, scene, reviewer_id=scene.second_id)
    assert failure.value.code == "reviewer_is_fixed"

    # Отзыв повторной отправки правило не отменяет.
    assert (await submit(db, scene)).reviewer_id == scene.first_id
    await review.withdraw(
        db, company_id=scene.company_id, actor_id=scene.product_id, test_id=scene.test_id
    )
    test = await submit(db, scene)
    assert (test.reviewer_id, test.review_taken_at) == (scene.first_id, None)

    await take(db, scene, scene.first_id)
    approval = await approve(db, scene, scene.first_id)

    history = await review.list_approvals(db, company_id=scene.company_id, test_id=scene.test_id)
    assert [item.decision for item in history] == ["approved", "returned"]
    assert approval.plan_version_id != returned.plan_version_id


async def test_returned_test_goes_to_the_pool_if_the_analyst_left(
    db: AsyncSession, scene: Scene
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await send_back(db, scene, scene.first_id)
    await org.set_member_status(
        db,
        company_id=scene.company_id,
        user_id=scene.first_id,
        disabled=True,
        actor_id=scene.owner_id,
    )
    await db.commit()

    assert (await submit(db, scene)).reviewer_id is None


@pytest.mark.parametrize(
    "statement",
    ["UPDATE approval SET comment = 'ок' WHERE id = :id", "DELETE FROM approval WHERE id = :id"],
)
async def test_approval_is_append_only(db: AsyncSession, scene: Scene, statement: str) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    approval = await send_back(db, scene, scene.first_id)

    with pytest.raises(DBAPIError, match="append-only"):
        await db.execute(text(statement), {"id": approval.id})


async def test_another_company_sees_no_review(db: AsyncSession, scene: Scene) -> None:
    other = await build_scene(db)
    await submit(db, scene)

    with pytest.raises(NotFoundError):
        await review.take(
            db, company_id=other.company_id, actor_id=other.first_id, test_id=scene.test_id
        )
    await take(db, scene, scene.first_id)
    await send_back(db, scene, scene.first_id)
    assert await repo.list_approvals(db, company_id=other.company_id, test_id=scene.test_id) == []
