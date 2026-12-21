"""Письма о тесте после одобрения (S15) и плановая задача (L2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_5.test_review import Scene
from tests.stage_5.test_review_letters import read_letter, sent_to
from tests.stage_6.test_launch import (
    build_approved,
    decide,
    finish,
    load,
    noon,
    request,
    start,
    stop,
    today,
)
from verdict.config import Settings
from verdict.modules.notify import service as notify
from verdict.modules.notify.mailer import MemoryMailer
from verdict.modules.notify.models import Notification, NotificationKind
from verdict.modules.org import service as org
from verdict.modules.org.models import Locale, User
from verdict.modules.tests import models
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.tests.tasks import finish_due
from verdict.worker import use_sessions

pytestmark = pytest.mark.stage_6

K = NotificationKind


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    return await build_approved(db)


# --- кому ---------------------------------------------------------------------------------


async def test_a_request_goes_to_the_design_reviewer(db: AsyncSession, scene: Scene) -> None:
    await request(db, scene)
    assert await sent_to(db, scene, K.PLAN_CHANGE_REQUESTED) == {scene.first_id}


async def test_without_the_reviewer_a_request_goes_to_the_pool(
    db: AsyncSession, scene: Scene
) -> None:
    await org.set_member_status(
        db,
        company_id=scene.company_id,
        user_id=scene.first_id,
        disabled=True,
        actor_id=scene.owner_id,
    )
    await request(db, scene)
    assert await sent_to(db, scene, K.PLAN_CHANGE_REQUESTED) == {scene.second_id}


@pytest.mark.parametrize("ok", [True, False])
async def test_the_author_hears_the_decision(db: AsyncSession, scene: Scene, ok: bool) -> None:
    await decide(db, scene, await request(db, scene), ok=ok)
    kinds = (K.PLAN_CHANGE_APPROVED, K.PLAN_CHANGE_RETURNED)
    heard, silent = kinds if ok else reversed(kinds)
    assert await sent_to(db, scene, heard) == {scene.product_id}
    assert await sent_to(db, scene, silent) == set()


async def test_the_author_hears_when_an_analyst_changes_the_plan(
    db: AsyncSession, scene: Scene
) -> None:
    await request(db, scene, actor_id=scene.first_id)
    assert await sent_to(db, scene, K.PLAN_CHANGE_REQUESTED) == set()
    assert await sent_to(db, scene, K.PLAN_CHANGE_APPROVED) == {scene.product_id}


async def test_early_stop_tells_everyone_but_the_one_who_stopped(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    await stop(db, scene, actor=scene.second_id)
    assert await sent_to(db, scene, K.STOPPED_EARLY) == {scene.first_id, scene.product_id}


async def test_time_to_analyze_goes_to_the_author_and_the_reviewer(
    db: AsyncSession, scene: Scene
) -> None:
    await start(db, scene)
    assert await finish(db, scene, noon(today() + timedelta(days=14)))
    assert await sent_to(db, scene, K.ANALYSIS_DUE) == {scene.product_id, scene.first_id}


async def test_an_overdue_decision_is_announced_once(db: AsyncSession, scene: Scene) -> None:
    """Решение основателя: тест ждёт решения, и об этом уходит уведомление."""
    await start(db, scene)
    change = await request(db, scene)
    await finish(db, scene, noon(today() + timedelta(days=13)))
    assert await sent_to(db, scene, K.PLAN_CHANGE_OVERDUE) == set()

    late = noon(today() + timedelta(days=14))
    await finish(db, scene, late)
    await finish(db, scene, late + timedelta(days=1))
    people = {scene.first_id, scene.second_id, scene.product_id}
    # `sent_to` сам проверяет, что письмо каждому одно.
    assert await sent_to(db, scene, K.PLAN_CHANGE_OVERDUE) == people
    assert (await load(db, scene)).status == Status.RUNNING
    assert await sent_to(db, scene, K.ANALYSIS_DUE) == set()

    await decide(db, scene, change, ok=False, at=late + timedelta(days=1))
    assert await sent_to(db, scene, K.ANALYSIS_DUE) == {scene.product_id, scene.first_id}


# --- что написано -------------------------------------------------------------------------


async def test_a_request_letter_shows_the_reason_and_the_change(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    await start(db, scene)
    await request(db, scene, reason="Мало данных <b>за неделю</b>")
    letter = await read_letter(db, scene, K.PLAN_CHANGE_REQUESTED, mailer, settings)
    assert "- Срок, дней: — → 21" in letter.text.splitlines()
    assert "Мало данных <b>за неделю</b>" in letter.text
    # Причину пишет человек: разметкой письма она стать не должна.
    assert "<b>за неделю" not in letter.html
    assert f"{settings.public_url}/tests/{scene.test_id}" in letter.text


async def test_letters_give_dates_and_reasons_in_the_readers_language(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    await start(db, scene)
    await request(db, scene, actor_id=scene.first_id)
    letter = await read_letter(db, scene, K.PLAN_CHANGE_APPROVED, mailer, settings)
    stop_on = today() + timedelta(days=21)
    assert f"Плановая остановка: {stop_on:%d.%m.%Y}." in letter.text

    await db.execute(update(User).where(User.id == scene.product_id).values(locale=Locale.EN))
    await stop(db, scene, actor=scene.first_id)
    letter = await read_letter(db, scene, K.STOPPED_EARLY, mailer, settings)
    assert "Reason: a failure or harm." in letter.text
    assert "Упала оплата" in letter.text


@pytest.mark.parametrize("locale", list(Locale))
async def test_every_letter_is_written_in_both_languages(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings, locale: Locale
) -> None:
    """StrictUndefined: переменная, забытая в одном из языков, уронила бы отправку."""
    await db.execute(update(User).where(User.company_id == scene.company_id).values(locale=locale))
    await start(db, scene)
    late = noon(today() + timedelta(days=14))
    change = await request(db, scene)
    await finish(db, scene, late)
    await decide(db, scene, change, ok=False)
    await decide(db, scene, await request(db, scene), ok=True)
    await finish(db, scene, noon(today() + timedelta(days=21)))
    for kind in (
        K.PLAN_CHANGE_REQUESTED,
        K.PLAN_CHANGE_OVERDUE,
        K.PLAN_CHANGE_RETURNED,
        K.PLAN_CHANGE_APPROVED,
        K.ANALYSIS_DUE,
    ):
        letter = await read_letter(db, scene, kind, mailer, settings)
        assert str(scene.test_id) in letter.text
        assert str(scene.test_id) in letter.html
        assert "None" not in letter.text


# --- плановая задача ----------------------------------------------------------------------


async def test_the_periodic_task_moves_the_test_and_queues_the_letters(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    scene: Scene,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued: set[uuid.UUID] = set()

    async def remember(notification: Notification | None) -> None:
        assert notification is not None
        queued.add(notification.user_id)

    monkeypatch.setattr(notify, "deliver_later", remember)
    await start(db, scene)
    past = (datetime.now(UTC) - timedelta(days=2)).date()
    await db.execute(
        update(models.Test).where(models.Test.id == scene.test_id).values(planned_stop=past)
    )
    await db.commit()
    use_sessions(sessions)
    try:
        assert await finish_due() >= 1
    finally:
        use_sessions(None)
    db.expire_all()
    assert (await load(db, scene)).status == Status.ANALYSIS_DUE
    assert {scene.product_id, scene.first_id} <= queued
