"""Запуск, изменение плана и остановка (L1, L2, N15): таблица 15.3 построчно."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.stage_5.test_review import (
    Scene,
    add_member,
    add_sql,
    approve,
    build_scene,
    submit,
    take,
)
from verdict.core.errors import ConflictError, ForbiddenError, NotFoundError
from verdict.modules.audit.models import AuditLog
from verdict.modules.org import service as org
from verdict.modules.org.models import Role
from verdict.modules.tests import launch, models, repo
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import ApprovalKind, PlanChangeStatus, StopReason
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_6

MOSCOW = ZoneInfo("Europe/Moscow")


# Трафик, при котором расчётный срок — 14 дней.
UNITS_PER_DAY = 8300


async def build_approved(db: AsyncSession, units_per_day: float | None = UNITS_PER_DAY) -> Scene:
    """Одобренный тест продакта с настоящим предрасчётом."""
    built = await build_scene(db)
    version = await tests.update_plan_fields(
        db,
        company_id=built.company_id,
        actor_id=built.product_id,
        test_id=built.test_id,
        fields={"baseline_value": 0.1, "units_per_day": units_per_day},
    )
    await tests.recompute(db, version=version)
    await add_sql(db, built, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, built)
    await take(db, built, built.first_id)
    await approve(db, built, built.first_id)
    return built


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    built = await build_approved(db)
    assert (await in_force(db, built)).estimate["days"] == 14
    return built


def now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return now().astimezone(MOSCOW).date()


def noon(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=MOSCOW)


async def load(db: AsyncSession, scene: Scene) -> models.Test:
    return await tests.get_test(db, company_id=scene.company_id, test_id=scene.test_id)


async def in_force(db: AsyncSession, scene: Scene) -> models.TestPlanVersion:
    version = await tests.current_plan(db, test=await load(db, scene))
    assert version is not None
    return version


async def start(db: AsyncSession, scene: Scene, **extra: Any) -> models.Test:
    test = await launch.start(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        started_on=today(),
        now=now(),
        **extra,
    )
    await db.commit()
    return test


async def request(
    db: AsyncSession,
    scene: Scene,
    *,
    actor_id: uuid.UUID | None = None,
    fields: dict[str, Any] | None = None,
    reason: str = "Не набрали выборку",
    at: datetime | None = None,
) -> models.PlanChange:
    version = await in_force(db, scene)
    change = await launch.request_change(
        db,
        company_id=scene.company_id,
        actor_id=actor_id or scene.product_id,
        test_id=scene.test_id,
        version_id=version.id,
        fields=fields or {"duration_days": 21},
        reason=reason,
        now=at or now(),
    )
    await db.commit()
    return change


async def decide(
    db: AsyncSession,
    scene: Scene,
    change: models.PlanChange,
    *,
    ok: bool,
    actor_id: uuid.UUID | None = None,
    at: datetime | None = None,
) -> None:
    common: dict[str, Any] = {
        "company_id": scene.company_id,
        "actor_id": actor_id or scene.second_id,
        "test_id": scene.test_id,
        "change_id": change.id,
        "now": at or now(),
    }
    if ok:
        await launch.approve_change(db, **common)
    else:
        await launch.return_change(db, **common, comment="Выборки хватает")
    await db.commit()


async def stop(
    db: AsyncSession, scene: Scene, details: str = "Упала оплата", actor: uuid.UUID | None = None
) -> models.Test:
    test = await launch.stop_early(
        db,
        company_id=scene.company_id,
        actor_id=actor or scene.product_id,
        test_id=scene.test_id,
        reason=StopReason.HARM,
        details=details,
        now=now(),
    )
    await db.commit()
    return test


async def finish(db: AsyncSession, scene: Scene, at: datetime) -> bool:
    """Плановая задача в момент `at`. База общая, поэтому смотрим только свой тест."""
    finished = [test.id for test in await launch.finish_due(db, now=at)]
    await db.commit()
    return scene.test_id in finished


# --- запуск (L1) ------------------------------------------------------------------------


async def test_start_sets_the_stop_date_from_the_plan(db: AsyncSession, scene: Scene) -> None:
    test = await start(db, scene)

    assert test.status == Status.RUNNING
    assert test.planned_stop == today() + timedelta(days=14)
    assert test.started_at is not None
    local = test.started_at.astimezone(MOSCOW)
    assert (local.date(), local.hour) == (today(), 0)


@pytest.mark.parametrize("shift", [-1, 1])
async def test_start_date_is_between_the_approval_and_today(
    db: AsyncSession, scene: Scene, shift: int
) -> None:
    with pytest.raises(ConflictError) as failure:
        await launch.start(
            db,
            company_id=scene.company_id,
            actor_id=scene.product_id,
            test_id=scene.test_id,
            started_on=today() + timedelta(days=shift),
            now=now(),
        )
    assert failure.value.code == "start_date_invalid"


async def test_a_plan_without_duration_needs_a_stop_date(db: AsyncSession) -> None:
    scene = await build_approved(db, units_per_day=None)
    with pytest.raises(ConflictError) as failure:
        await start(db, scene)
    assert failure.value.code == "stop_date_required"
    await db.rollback()

    stop_on = today() + timedelta(days=10)
    assert (await start(db, scene, planned_stop=stop_on)).planned_stop == stop_on

    # Правка, которая срока не касается, названную при запуске дату не трогает.
    change = await request(db, scene, fields={"audience": "Только новые"})
    await decide(db, scene, change, ok=True)
    assert (await load(db, scene)).planned_stop == stop_on


async def test_start_cannot_quietly_change_the_approved_duration(
    db: AsyncSession, scene: Scene
) -> None:
    with pytest.raises(ConflictError) as failure:
        await start(db, scene, planned_stop=today() + timedelta(days=3))
    assert failure.value.code == "stop_date_fixed"


async def test_another_product_cannot_run_the_test_but_an_analyst_can(
    db: AsyncSession, scene: Scene
) -> None:
    other = await add_member(db, scene.company_id, scene.owner_id, Role.PRODUCT)
    await db.commit()
    with pytest.raises(ForbiddenError) as failure:
        await launch.start(
            db,
            company_id=scene.company_id,
            actor_id=other,
            test_id=scene.test_id,
            started_on=today(),
            now=now(),
        )
    assert failure.value.code == "launch_not_allowed"
    await db.rollback()

    await start(db, scene)
    assert (await stop(db, scene, actor=scene.second_id)).status == Status.STOPPED_EARLY


async def test_another_company_does_not_see_the_test(db: AsyncSession, scene: Scene) -> None:
    stranger = await build_scene(db)
    with pytest.raises(NotFoundError):
        await launch.start(
            db,
            company_id=stranger.company_id,
            actor_id=stranger.owner_id,
            test_id=scene.test_id,
            started_on=today(),
            now=now(),
        )


# --- 15.3: сдвиг даты запуска -------------------------------------------------------------


async def test_moving_the_launch_applies_at_once_and_is_logged(
    db: AsyncSession, scene: Scene
) -> None:
    before = await in_force(db, scene)
    target = today() + timedelta(days=5)

    test = await launch.move_start(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        planned_start=target,
        reason="Релиз переехал",
        now=now(),
    )
    await db.commit()

    assert test.planned_start == target
    assert test.status == Status.APPROVED
    assert (await in_force(db, scene)).id == before.id
    details = await db.scalar(
        select(AuditLog.details).where(
            AuditLog.object_id == test.id, AuditLog.action == "test.planned_start"
        )
    )
    assert details is not None
    assert (details["to"], details["reason"]) == (target.isoformat(), "Релиз переехал")


async def test_a_running_test_cannot_move_its_launch(db: AsyncSession, scene: Scene) -> None:
    await start(db, scene)
    with pytest.raises(ConflictError) as failure:
        await launch.move_start(
            db,
            company_id=scene.company_id,
            actor_id=scene.product_id,
            test_id=scene.test_id,
            planned_start=today() + timedelta(days=5),
            reason="Релиз переехал",
            now=now(),
        )
    assert failure.value.code == "test_not_approved"


# --- 15.3: продление, сокращение, другие поля ---------------------------------------------


@pytest.mark.parametrize("running", [False, True], ids=["not-started", "running"])
@pytest.mark.parametrize(
    "fields",
    [{"duration_days": 21}, {"duration_days": 7}, {"audience": "Только новые"}],
    ids=["extend", "shorten", "other-field"],
)
async def test_a_plan_change_needs_a_new_version_and_approval(
    db: AsyncSession, scene: Scene, running: bool, fields: dict[str, Any]
) -> None:
    if running:
        await start(db, scene)
    status = Status.RUNNING if running else Status.APPROVED
    old = await in_force(db, scene)
    old_plan, old_stop = dict(old.plan), (await load(db, scene)).planned_stop

    change = await request(db, scene, fields=fields)

    # До решения всё по-прежнему: и статус, и план, и дата.
    test = await load(db, scene)
    assert change.status == PlanChangeStatus.PENDING
    assert (test.status, test.approved_version_id) == (status, old.id)
    assert test.planned_stop == old_stop

    await decide(db, scene, change, ok=True)

    test = await load(db, scene)
    assert change.status == PlanChangeStatus.APPROVED
    assert test.status == status
    current = await in_force(db, scene)
    assert current.id == change.version_id
    assert current.number == old.number + 1
    assert current.frozen_at is not None
    assert {name: current.plan[name] for name in fields} == fields
    # Старая версия цела.
    await db.refresh(old)
    assert old.plan == old_plan
    days = fields.get("duration_days", 14)
    assert test.planned_stop == (today() + timedelta(days=days) if running else None)
    signed = (await repo.list_approvals(db, company_id=scene.company_id, test_id=test.id))[0]
    assert (signed.kind, signed.plan_version_id) == (ApprovalKind.PLAN_CHANGE, current.id)


async def test_start_uses_the_changed_duration(db: AsyncSession, scene: Scene) -> None:
    await decide(db, scene, await request(db, scene), ok=True)
    assert (await start(db, scene)).planned_stop == today() + timedelta(days=21)


async def test_a_pending_change_blocks_the_launch_and_a_second_change(
    db: AsyncSession, scene: Scene
) -> None:
    await request(db, scene)
    for attempt in (start(db, scene), request(db, scene)):
        with pytest.raises(ConflictError) as failure:
            await attempt
        assert failure.value.code == "plan_change_pending"
        await db.rollback()


async def test_returned_change_leaves_the_old_plan_and_the_next_one_builds_on_it(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    old = await in_force(db, scene)
    change = await request(db, scene, fields={"audience": "Только новые"})
    await decide(db, scene, change, ok=False)

    assert change.status == PlanChangeStatus.RETURNED
    assert (await in_force(db, scene)).id == old.id

    again = await request(db, scene)
    version = await repo.get_plan_version(
        db, company_id=scene.company_id, version_id=again.version_id
    )
    assert version is not None
    assert version.plan["duration_days"] == 21
    assert version.plan.get("audience", "") == old.plan.get("audience", "")


async def test_the_author_never_signs_their_own_change(db: AsyncSession, scene: Scene) -> None:
    change = await request(db, scene)
    with pytest.raises(ForbiddenError) as failure:
        await decide(db, scene, change, ok=True, actor_id=scene.product_id)
    assert failure.value.code == "own_test_review"


async def test_an_approver_signs_their_own_change_at_once(db: AsyncSession, scene: Scene) -> None:
    await start(db, scene)
    change = await request(db, scene, actor_id=scene.first_id)

    assert change.status == PlanChangeStatus.APPROVED
    assert (await load(db, scene)).planned_stop == today() + timedelta(days=21)
    signed = (await repo.list_approvals(db, company_id=scene.company_id, test_id=scene.test_id))[0]
    assert (signed.kind, signed.reviewer_id) == (ApprovalKind.PLAN_CHANGE, scene.first_id)


async def test_an_owner_who_is_not_an_approver_waits_for_one(
    db: AsyncSession, scene: Scene
) -> None:
    change = await request(db, scene, actor_id=scene.owner_id)
    assert change.status == PlanChangeStatus.PENDING


async def test_only_the_requester_withdraws(db: AsyncSession, scene: Scene) -> None:
    change = await request(db, scene)
    common: dict[str, Any] = {
        "company_id": scene.company_id,
        "test_id": scene.test_id,
        "change_id": change.id,
        "now": now(),
    }
    with pytest.raises(ForbiddenError) as failure:
        await launch.withdraw_change(db, actor_id=scene.first_id, **common)
    assert failure.value.code == "plan_change_not_yours"
    await db.rollback()

    closed = await launch.withdraw_change(db, actor_id=scene.product_id, **common)
    assert closed.status == PlanChangeStatus.WITHDRAWN


@pytest.mark.parametrize(
    ("fields", "reason", "code"),
    [
        ({"duration_days": 21}, "  ", "change_reason_required"),
        ({"variants": 2}, "Просто так", "plan_unchanged"),
    ],
)
async def test_a_change_needs_a_reason_and_a_difference(
    db: AsyncSession, scene: Scene, fields: dict[str, Any], reason: str, code: str
) -> None:
    with pytest.raises(ConflictError) as failure:
        await request(db, scene, fields=fields, reason=reason)
    assert failure.value.code == code


async def test_the_new_duration_cannot_end_in_the_past(db: AsyncSession, scene: Scene) -> None:
    await start(db, scene)
    with pytest.raises(ConflictError) as failure:
        await request(db, scene, fields={"duration_days": 3}, at=noon(today() + timedelta(days=5)))
    assert failure.value.code == "stop_date_in_past"


async def test_the_catalog_does_not_leak_into_a_changed_plan(
    db: AsyncSession, scene: Scene
) -> None:
    """Правило 15.2: новый SQL метрики не меняет одобренный тест — и через правку тоже."""
    pinned = (await in_force(db, scene)).metric_version_id
    await add_sql(db, scene, "select 2 as unit_id, 1 as value", verified=True)
    await decide(db, scene, await request(db, scene), ok=True)
    assert (await in_force(db, scene)).metric_version_id == pinned


async def test_a_changed_duration_shows_the_effect_it_can_catch(
    db: AsyncSession, scene: Scene
) -> None:
    reached = []
    for days in (7, 21):
        change = await request(db, scene, actor_id=scene.first_id, fields={"duration_days": days})
        assert change.status == PlanChangeStatus.APPROVED
        reached.append((await in_force(db, scene)).estimate["duration_mde_relative"])
    assert reached[0] > reached[1] > 0


async def test_two_decisions_at_once_leave_one(engine: AsyncEngine) -> None:
    """Настоящая гонка: два соединения, поэтому данные фиксируются по-настоящему."""
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        scene = await build_approved(session)
        change = await request(session, scene)

    async def attempt(actor_id: uuid.UUID) -> str:
        async with factory() as session:
            try:
                await decide(session, scene, change, ok=True, actor_id=actor_id)
            except ConflictError as error:
                return error.code
            return "ok"

    outcome = await asyncio.gather(attempt(scene.first_id), attempt(scene.second_id))
    assert sorted(outcome) == ["ok", "plan_change_not_pending"]


# --- 15.3: досрочная остановка ------------------------------------------------------------


async def test_early_stop_keeps_the_reason_and_closes_the_pending_change(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    change = await request(db, scene)

    test = await stop(db, scene)

    assert test.status == Status.STOPPED_EARLY
    assert (test.stop_reason, test.stop_details) == (StopReason.HARM, "Упала оплата")
    assert test.stopped_at is not None
    assert change.status == PlanChangeStatus.CANCELLED


async def test_early_stop_without_an_explanation_is_impossible(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    with pytest.raises(ConflictError) as failure:
        await stop(db, scene, details="   ")
    assert failure.value.code == "stop_details_required"
    await db.rollback()

    # И в обход сервиса тоже.
    with pytest.raises(IntegrityError):
        await db.execute(
            text("UPDATE test SET status = 'stopped_early' WHERE id = :id"), {"id": scene.test_id}
        )


async def test_only_a_running_test_is_stopped(db: AsyncSession, scene: Scene) -> None:
    with pytest.raises(ConflictError) as failure:
        await stop(db, scene)
    assert failure.value.code == "test_not_running"


# --- перевод по дате (L2) -----------------------------------------------------------------


@pytest.mark.parametrize("zone", ["Asia/Vladivostok", "Europe/Moscow", "America/Los_Angeles"])
async def test_the_test_is_due_at_midnight_of_the_company(
    db: AsyncSession, scene: Scene, zone: str
) -> None:
    company = await org.get_company(db, scene.company_id)
    assert company is not None
    company.timezone = zone
    local = ZoneInfo(zone)
    test = await launch.start(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        started_on=now().astimezone(local).date(),
        now=now(),
    )
    await db.commit()
    assert test.planned_stop is not None
    day = test.planned_stop
    midnight = datetime(day.year, day.month, day.day, tzinfo=local)

    assert not await finish(db, scene, midnight - timedelta(minutes=1))
    assert await finish(db, scene, midnight)

    test = await load(db, scene)
    assert test.status == Status.ANALYSIS_DUE
    assert test.stopped_at == midnight
    # Второй проход ничего не находит.
    assert not await finish(db, scene, midnight + timedelta(hours=1))


async def test_a_pending_change_holds_the_test_until_the_decision(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    change = await request(db, scene)
    late = noon(today() + timedelta(days=15))

    assert not await finish(db, scene, late)
    assert (await load(db, scene)).status == Status.RUNNING

    await decide(db, scene, change, ok=True, at=late)
    assert (await load(db, scene)).status == Status.RUNNING
    assert await finish(db, scene, noon(today() + timedelta(days=21)))


async def test_refusal_after_the_stop_date_sends_the_test_to_analysis(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    change = await request(db, scene)
    await decide(db, scene, change, ok=False, at=noon(today() + timedelta(days=15)))
    assert (await load(db, scene)).status == Status.ANALYSIS_DUE


async def test_a_disabled_company_is_left_alone(db: AsyncSession, scene: Scene) -> None:
    await start(db, scene)
    company = await org.get_company(db, scene.company_id)
    assert company is not None
    company.status = "disabled"
    await db.commit()
    assert not await finish(db, scene, noon(today() + timedelta(days=30)))
