"""Письма проверки дизайна (S15) и напоминание через 2 рабочих дня (15.4, N14)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_5.test_review import (
    Scene,
    add_sql,
    approve,
    build_scene,
    latest,
    send_back,
    submit,
    take,
)
from verdict.config import Settings
from verdict.core.workdays import add_working_days
from verdict.modules.notify import service as notify
from verdict.modules.notify.mailer import Letter, MemoryMailer
from verdict.modules.notify.models import Notification, NotificationKind
from verdict.modules.notify.render import FIELD_NAMES
from verdict.modules.org import service as org
from verdict.modules.org.models import CompanyStatus, Locale, User, UserStatus
from verdict.modules.tests import letters, models, review
from verdict.modules.tests.tasks import remind_reviews
from verdict.worker import use_sessions

pytestmark = pytest.mark.stage_5

MOSCOW = ZoneInfo("Europe/Moscow")
# Среда, 12:00 по Москве.
WEDNESDAY = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
K = NotificationKind


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    scene = await build_scene(db)
    # Владелец в сцене только приглашён, а неработающим в Verdict не пишем.
    await db.execute(update(User).where(User.id == scene.owner_id).values(status=UserStatus.ACTIVE))
    await db.commit()
    return scene


async def sent_to(db: AsyncSession, scene: Scene, kind: NotificationKind) -> set[uuid.UUID]:
    rows = list(
        await db.scalars(
            select(Notification.user_id).where(
                Notification.company_id == scene.company_id, Notification.kind == kind
            )
        )
    )
    assert len(rows) == len(set(rows)), "одному человеку — одно письмо"
    return set(rows)


async def read_letter(
    db: AsyncSession, scene: Scene, kind: NotificationKind, mailer: MemoryMailer, settings: Settings
) -> Letter:
    notification = await db.scalar(
        select(Notification).where(
            Notification.company_id == scene.company_id, Notification.kind == kind
        )
    )
    assert notification is not None
    await notify.deliver(db, notification.id, settings=settings)
    return mailer.sent[-1]


async def edit_effect(db: AsyncSession, scene: Scene) -> None:
    await review.edit_plan(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        version_id=(await latest(db, scene)).id,
        fields={"baseline_value": 0.1, "units_per_day": 4000, "audience": "Новые <b>люди</b>"},
        answers={"expected_effect": 0.1},
    )
    await db.commit()


async def sent_at(db: AsyncSession, scene: Scene, moment: datetime) -> None:
    await db.execute(
        update(models.Test).where(models.Test.id == scene.test_id).values(status_changed_at=moment)
    )
    await db.commit()


async def remind(db: AsyncSession, now: datetime) -> None:
    await letters.remind_overdue(db, now=now)
    await db.commit()


# --- кому ---------------------------------------------------------------------------------


async def test_request_goes_to_the_whole_pool(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    assert await sent_to(db, scene, K.DESIGN_REVIEW_REQUESTED) == {scene.first_id, scene.second_id}


async def test_request_to_a_chosen_analyst_goes_only_to_them(
    db: AsyncSession, scene: Scene
) -> None:
    await submit(db, scene, reviewer_id=scene.second_id)
    assert await sent_to(db, scene, K.DESIGN_REVIEW_REQUESTED) == {scene.second_id}


async def test_the_author_hears_about_every_step(db: AsyncSession, scene: Scene) -> None:
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    # Повторное нажатие не событие: второго письма нет (`sent_to` это проверяет).
    await take(db, scene, scene.first_id)
    await edit_effect(db, scene)
    await send_back(db, scene, scene.first_id)
    await submit(db, scene)
    await db.execute(
        update(Notification)
        .where(Notification.kind == K.DESIGN_REVIEW_TAKEN)
        .values(kind=K.MEMBER_JOINED)
    )
    await take(db, scene, scene.first_id)
    await approve(db, scene, scene.first_id)

    for kind in (
        K.DESIGN_REVIEW_TAKEN,
        K.DESIGN_PLAN_CHANGED,
        K.DESIGN_RETURNED,
        K.DESIGN_APPROVED,
    ):
        assert await sent_to(db, scene, kind) == {scene.product_id}


async def test_disabled_author_gets_no_letters(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await org.set_member_status(
        db,
        company_id=scene.company_id,
        user_id=scene.product_id,
        disabled=True,
        actor_id=scene.owner_id,
    )
    await take(db, scene, scene.first_id)
    assert await sent_to(db, scene, K.DESIGN_REVIEW_TAKEN) == set()


async def test_rolled_back_action_leaves_no_letter(
    db: AsyncSession, scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued: list[uuid.UUID] = []

    async def remember(notification: Notification | None) -> None:
        assert notification is not None
        queued.append(notification.id)

    monkeypatch.setattr(notify, "deliver_later", remember)

    async def send() -> None:
        await review.submit(
            db, company_id=scene.company_id, actor_id=scene.product_id, test_id=scene.test_id
        )

    await send()
    await db.rollback()
    assert await notify.deliver_queued(db) == 0
    assert await sent_to(db, scene, K.DESIGN_REVIEW_REQUESTED) == set()

    await send()
    await db.commit()
    assert await notify.deliver_queued(db) == 2
    # Второй вызов ничего не дублирует.
    assert await notify.deliver_queued(db) == 0
    assert len(queued) == 2


# --- что написано ---------------------------------------------------------------------------


async def test_plan_change_letter_shows_before_and_after(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await edit_effect(db, scene)

    letter = await read_letter(db, scene, K.DESIGN_PLAN_CHANGED, mailer, settings)

    lines = letter.text.splitlines()
    assert "- Ожидаемый эффект: 0.05 → 0.1" in lines
    assert "- Базовое значение: — → 0.1" in lines
    assert any(line.startswith("- Выборка всего: 10000 → ") for line in lines)
    assert "alpha" not in letter.text
    assert f"{settings.public_url}/tests/{scene.test_id}" in letter.text
    # Текст плана пишет человек: разметкой письма он стать не должен.
    assert "<b>люди" not in letter.html


async def test_return_letter_names_fields_and_comment(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await send_back(db, scene, scene.first_id, comment="Эффект завышен\nвдвое")

    letter = await read_letter(db, scene, K.DESIGN_RETURNED, mailer, settings)

    assert "Эффект завышен\nвдвое" in letter.text
    assert "Что исправить: Ожидаемый эффект." in letter.text


async def test_letter_speaks_the_language_of_its_reader(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    await db.execute(update(User).where(User.id == scene.product_id).values(locale=Locale.EN))
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await send_back(db, scene, scene.first_id)

    letter = await read_letter(db, scene, K.DESIGN_RETURNED, mailer, settings)

    assert letter.subject.startswith("Design returned: ")
    assert "Fields to fix: Expected effect." in letter.text


async def test_line_break_in_the_test_name_does_not_break_the_subject(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    name = f"Кнопка\r\nBcc: x@example.com {uuid.uuid4().hex[:6]}"
    await db.execute(update(models.Test).where(models.Test.id == scene.test_id).values(name=name))
    await submit(db, scene)
    letter = await read_letter(db, scene, K.DESIGN_REVIEW_REQUESTED, mailer, settings)
    assert "\n" not in letter.subject
    assert "\r" not in letter.subject


def test_every_plan_field_has_a_name_in_letters() -> None:
    assert set(FIELD_NAMES) >= review.REFERABLE_FIELDS
    assert all({"ru", "en"} <= set(names) for names in FIELD_NAMES.values())


# --- рабочие дни -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "due"),
    [
        # Среда → пятница, в то же время.
        (datetime(2026, 12, 16, 12), datetime(2026, 12, 18, 12)),
        # Четверг и пятница перешагивают выходные.
        (datetime(2026, 12, 17, 12), datetime(2026, 12, 21, 12)),
        (datetime(2026, 12, 18, 18), datetime(2026, 12, 22, 18)),
        # Выходной: отсчёт с начала понедельника.
        (datetime(2026, 12, 19, 15), datetime(2026, 12, 23, 0)),
        (datetime(2026, 12, 20, 23), datetime(2026, 12, 23, 0)),
    ],
)
def test_two_working_days(start: datetime, due: datetime) -> None:
    found = add_working_days(start.replace(tzinfo=MOSCOW), 2, zone=MOSCOW)
    assert found == due.replace(tzinfo=MOSCOW)


def test_working_days_follow_the_local_calendar() -> None:
    """22:00 воскресенья по UTC — понедельник, час ночи в Москве."""
    start = datetime(2026, 12, 20, 22, tzinfo=UTC)
    assert add_working_days(start, 2, zone=MOSCOW) == datetime(2026, 12, 23, 1, tzinfo=MOSCOW)


# --- напоминание -----------------------------------------------------------------------------


async def test_reminder_goes_once_to_approvers_and_the_owner(
    db: AsyncSession, scene: Scene
) -> None:
    await submit(db, scene)
    await sent_at(db, scene, WEDNESDAY)

    await remind(db, WEDNESDAY + timedelta(days=2, minutes=-1))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == set()

    await remind(db, WEDNESDAY + timedelta(days=2))
    await remind(db, WEDNESDAY + timedelta(days=5))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == {
        scene.owner_id,
        scene.first_id,
        scene.second_id,
    }


async def test_reminder_about_a_chosen_analyst_skips_the_rest_of_the_pool(
    db: AsyncSession, scene: Scene
) -> None:
    await submit(db, scene, reviewer_id=scene.second_id)
    await sent_at(db, scene, WEDNESDAY)
    await remind(db, WEDNESDAY + timedelta(days=3))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == {scene.owner_id, scene.second_id}


async def test_working_days_follow_the_company_timezone(db: AsyncSession, scene: Scene) -> None:
    """22:00 воскресенья по UTC: в Москве уже понедельник, в Лос-Анджелесе — нет."""
    company = await org.get_company(db, scene.company_id)
    assert company is not None
    company.timezone = "America/Los_Angeles"
    sunday = datetime(2026, 12, 20, 22, tzinfo=UTC)
    await submit(db, scene)
    await sent_at(db, scene, sunday)
    await remind(db, sunday + timedelta(days=2))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == set()
    await remind(db, sunday + timedelta(days=3))
    assert scene.owner_id in await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE)


async def test_weekend_does_not_count(db: AsyncSession, scene: Scene) -> None:
    friday = WEDNESDAY + timedelta(days=2)
    await submit(db, scene)
    await sent_at(db, scene, friday)
    await remind(db, friday + timedelta(days=3))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == set()
    await remind(db, friday + timedelta(days=4))
    assert scene.owner_id in await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE)


async def test_taken_review_is_not_reminded_about(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await sent_at(db, scene, WEDNESDAY)
    await remind(db, WEDNESDAY + timedelta(days=9))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == set()


async def test_new_submission_gets_its_own_reminder(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await sent_at(db, scene, WEDNESDAY)
    await remind(db, WEDNESDAY + timedelta(days=3))
    await review.withdraw(
        db, company_id=scene.company_id, actor_id=scene.product_id, test_id=scene.test_id
    )
    test = await submit(db, scene)
    assert test.review_reminded_at is None


async def test_disabled_company_gets_no_reminders(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await sent_at(db, scene, WEDNESDAY)
    company = await org.get_company(db, scene.company_id)
    assert company is not None
    company.status = CompanyStatus.DISABLED
    await db.commit()
    await remind(db, WEDNESDAY + timedelta(days=3))
    assert await sent_to(db, scene, K.DESIGN_REVIEW_OVERDUE) == set()


async def test_reminder_stays_inside_the_company(db: AsyncSession, scene: Scene) -> None:
    other = await build_scene(db)
    await submit(db, scene)
    await sent_at(db, scene, WEDNESDAY)
    await remind(db, WEDNESDAY + timedelta(days=3))
    assert await sent_to(db, other, K.DESIGN_REVIEW_OVERDUE) == set()


async def test_hourly_task_reminds_and_queues_the_letters(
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
    await submit(db, scene)
    # Неделя — больше двух рабочих дней, когда бы тест ни запустили.
    await sent_at(db, scene, datetime.now(UTC) - timedelta(days=7))
    use_sessions(sessions)
    try:
        assert await remind_reviews() >= 1
    finally:
        use_sessions(None)
    assert {scene.owner_id, scene.first_id, scene.second_id} <= queued
