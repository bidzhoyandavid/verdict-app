"""Сверка писем (этап 9, шаг 5; N3, S15, правила 15.3–15.4).

Контрольный набор ТЗ 17.11: каждое событие приходит нужным людям на их языке.

Три части:
- таблица S15 «письмо → кому → куда ведёт» покрывает все виды писем; у каждого
  есть шаблон и тема на обоих языках, ссылка ведёт на свой экран, а английское
  письмо написано по-английски;
- таблица раздела 5 «статус → письмо при входе» покрывает все статусы;
- сквозной путь теста от отправки до решения: на каждом шаге письмо получают
  ровно ожидаемые люди, и среди них все, чей теперь ход (кроме того, кто сделал шаг).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_3.conftest import demo_connection
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review import add_sql, approve, send_back, submit, take
from tests.stage_5.test_review_api import Crew
from tests.stage_6.test_launch import start, stop
from tests.stage_7.conftest import ASSIGNMENTS, METRIC_SQL, longer
from tests.stage_7.test_analysis_run import _answer, _launch, _start, _work
from tests.stage_9.test_turns import _card
from verdict.config import Settings
from verdict.modules.analysis import conclusion
from verdict.modules.analysis import service as analysis
from verdict.modules.analysis.models import AnalysisRun, AnalysisStatus
from verdict.modules.notify.models import Notification, NotificationKind
from verdict.modules.notify.render import SUBJECTS
from verdict.modules.notify.service import build_letter
from verdict.modules.org.models import Locale, User
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_9

K = NotificationKind
TEST = "/tests/{test_id}"

# S15 (screens-spec) и события этапов 5–9: письмо → кому → куда ведёт ссылка.
S15: dict[NotificationKind, tuple[str, str]] = {
    K.INVITE: ("приглашённому", "/invite#token="),
    K.PASSWORD_RESET: ("тому, кто сбрасывает пароль", "/reset-password#token="),
    K.MEMBER_JOINED: ("пригласившему", "/settings/members"),
    K.DESIGN_REVIEW_REQUESTED: ("выбранному аналитику, иначе пулу одобряющих", TEST),
    K.DESIGN_REVIEW_TAKEN: ("автору", TEST),
    K.DESIGN_REVIEW_OVERDUE: ("одобряющим и владельцу (15.4)", TEST),
    K.DESIGN_RETURNED: ("автору", TEST),
    K.DESIGN_APPROVED: ("автору", TEST),
    K.DESIGN_PLAN_CHANGED: ("автору", TEST),
    K.PLAN_CHANGE_REQUESTED: ("проверявшему аналитику (15.3)", TEST),
    K.PLAN_CHANGE_APPROVED: ("автору", TEST),
    K.PLAN_CHANGE_RETURNED: ("автору", TEST),
    K.PLAN_CHANGE_OVERDUE: ("автору и проверявшему", TEST),
    K.ANALYSIS_DUE: ("автору и проверявшему", TEST),
    K.STOPPED_EARLY: ("автору и проверявшему, кроме остановившего", TEST),
    K.DEV_TASK_EDITED: ("автору", TEST),
    K.ANALYSIS_CONFIRMATION_NEEDED: ("подписавшим план (15.5)", TEST),
    K.CONCLUSION_REVIEW_NEEDED: ("подписавшему план, ушёл — одобряющим (15.4)", TEST),
    K.CONCLUSION_RETURNED: ("автору", TEST),
    K.CONCLUSION_APPROVED: ("автору", TEST),
    K.TEST_DECIDED: ("автору и проверявшему вывод", TEST),
    K.METRIC_CHECK_NEEDED: ("аналитикам компании", "/settings/metrics?metric={metric_id}"),
}

# Раздел 5: письмо, с которым тест входит в статус. None — входят без письма:
# идею и дизайн заводит сам автор, «Идёт» никого не ждёт, анализ начинает тот,
# кто его ведёт.
ON_ENTRY: dict[Status, NotificationKind | None] = {
    Status.BACKLOG: None,
    Status.DESIGN: None,
    Status.DESIGN_RETURNED: K.DESIGN_RETURNED,
    Status.DESIGN_REVIEW: K.DESIGN_REVIEW_REQUESTED,
    Status.APPROVED: K.DESIGN_APPROVED,
    Status.RUNNING: None,
    Status.STOPPED_EARLY: K.STOPPED_EARLY,
    Status.ANALYSIS_DUE: K.ANALYSIS_DUE,
    Status.ANALYSIS: None,
    Status.CONCLUSION_REVIEW: K.CONCLUSION_REVIEW_NEEDED,
    Status.CONCLUSION_RETURNED: K.CONCLUSION_RETURNED,
    Status.CONCLUDED: K.CONCLUSION_APPROVED,
    Status.DECIDED: K.TEST_DECIDED,
}

# Значения — латиницей: в английском письме не должно остаться ни одной кириллицы.
PAYLOAD: dict[str, Any] = {
    "test_id": str(uuid.UUID(int=1)),
    "metric_id": str(uuid.UUID(int=2)),
    "company_name": "Acme",
    "inviter_name": "Boris",
    "team_names": ["Growth"],
    "role": "analyst",
    "member_name": "Anna",
    "member_email": "anna@example.com",
    "test_name": "Green button",
    "metric_name": "Order conversion",
    "actor_name": "Boris",
    "comment": "Check the baseline",
    "working_days": 2,
    "reason": "Too little data",
    "planned_stop": "2027-02-01",
    "stop_reason": "harm",
    "details": "Payments dropped",
    "decision": "extend",
    "deviations": 2,
}
CYRILLIC = re.compile("[а-яё]", re.IGNORECASE)


def test_every_letter_has_a_row_and_every_status_an_entry() -> None:
    assert set(S15) == set(NotificationKind)
    assert set(ON_ENTRY) == set(Status)


@pytest.mark.parametrize("kind", list(NotificationKind))
@pytest.mark.parametrize("locale", [Locale.RU, Locale.EN])
def test_the_letter_leads_to_its_screen_in_the_readers_language(
    kind: NotificationKind, locale: Locale, settings: Settings
) -> None:
    notification = Notification(
        company_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        to_email="anna@example.com",
        kind=kind,
        locale=locale.value,
        payload={"user_name": "Anna", **PAYLOAD},
    )
    letter = build_letter(notification, settings, token="t0ken")

    path = S15[kind][1].format(**PAYLOAD)
    assert f"{settings.public_url.rstrip('/')}{path}" in letter.text
    assert letter.subject.startswith(SUBJECTS[kind][locale.value].split("{")[0].strip())
    if locale is Locale.EN:
        assert not CYRILLIC.search(letter.subject + letter.text + letter.html)
    else:
        assert CYRILLIC.search(letter.subject)
        assert CYRILLIC.search(letter.text)


# --- сквозной путь ---------------------------------------------------------------------


class Mailbox:
    """Письма компании, пришедшие с прошлого взгляда."""

    def __init__(self, db: AsyncSession, crew: Crew) -> None:
        self.db = db
        self.crew = crew
        self.seen: set[uuid.UUID] = set()
        # Чей был ход до шага: письмо нужно тем, к кому ход перешёл только что.
        self.turn: set[uuid.UUID] = set()

    async def new(self) -> dict[NotificationKind, set[uuid.UUID]]:
        rows = (
            await self.db.scalars(
                select(Notification).where(Notification.company_id == self.crew.scene.company_id)
            )
        ).all()
        found: dict[NotificationKind, set[uuid.UUID]] = {}
        for row in rows:
            if row.id in self.seen:
                continue
            self.seen.add(row.id)
            found.setdefault(NotificationKind(row.kind), set()).add(row.user_id)
        return found


async def _step(
    api: AsyncClient,
    mailbox: Mailbox,
    *,
    status: Status,
    letters: dict[NotificationKind, set[User]],
    actor: User,
) -> None:
    got = await mailbox.new()
    assert got == {kind: {user.id for user in users} for kind, users in letters.items()}, status
    card = await _card(api, mailbox.crew, mailbox.crew.owner)
    assert card["status"] == status
    # К кому ход перешёл на этом шаге — тот узнал из письма. Сделавшему шаг
    # писать незачем, а кто уже держал ход, тому письмо пришло раньше.
    turn = {uuid.UUID(user_id) for user_id in card["waiting_on"]}
    handed = turn - mailbox.turn - {actor.id}
    mailbox.turn = turn
    told = set().union(*got.values()) if got else set()
    assert handed <= told, (status, handed, told)
    entry = ON_ENTRY[status]
    if entry is not None and handed:
        assert entry in got, status


async def _by_plan(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    run = await _start(db, crew, settings)
    run = await _work(db, await _launch(db, crew, run, crew.scene.product_id), settings)
    run = await _answer(db, crew, run)
    assert run.status == AnalysisStatus.DONE, run.error_detail
    return run


async def test_each_step_tells_exactly_the_people_whose_turn_it_is(
    api: AsyncClient, db: AsyncSession, settings: Settings, crew: Crew
) -> None:
    scene = crew.scene
    product, first, second = crew.product, crew.first, crew.second
    await demo_connection(db, settings, scene.company_id)
    version = await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={"baseline_value": 0.1, "units_per_day": 8300, **ASSIGNMENTS},
    )
    await tests.recompute(db, version=version)
    await add_sql(db, scene, METRIC_SQL, verified=True)
    mailbox = Mailbox(db, crew)
    await mailbox.new()

    await submit(db, scene)
    await _step(
        api,
        mailbox,
        status=Status.DESIGN_REVIEW,
        letters={K.DESIGN_REVIEW_REQUESTED: {first, second}},
        actor=product,
    )
    await take(db, scene, scene.first_id)
    await _step(
        api,
        mailbox,
        status=Status.DESIGN_REVIEW,
        letters={K.DESIGN_REVIEW_TAKEN: {product}},
        actor=first,
    )
    await send_back(db, scene, scene.first_id)
    await _step(
        api,
        mailbox,
        status=Status.DESIGN_RETURNED,
        letters={K.DESIGN_RETURNED: {product}},
        actor=first,
    )
    # После правок — тому же аналитику, а не всему пулу (15.4).
    await submit(db, scene)
    await _step(
        api,
        mailbox,
        status=Status.DESIGN_REVIEW,
        letters={K.DESIGN_REVIEW_REQUESTED: {first}},
        actor=product,
    )
    await take(db, scene, scene.first_id)
    await _step(
        api,
        mailbox,
        status=Status.DESIGN_REVIEW,
        letters={K.DESIGN_REVIEW_TAKEN: {product}},
        actor=first,
    )
    await approve(db, scene, scene.first_id)
    await _step(
        api,
        mailbox,
        status=Status.APPROVED,
        letters={K.DESIGN_APPROVED: {product}},
        actor=first,
    )
    await start(db, scene)
    await _step(api, mailbox, status=Status.RUNNING, letters={}, actor=product)
    await stop(db, scene)
    await _step(
        api,
        mailbox,
        status=Status.STOPPED_EARLY,
        letters={K.STOPPED_EARLY: {first}},
        actor=product,
    )

    run = await _start(db, crew, settings)
    await _step(api, mailbox, status=Status.ANALYSIS, letters={}, actor=product)
    run.deviations = [{"type": "outliers", "upper_q": 0.99}]
    await db.commit()
    run = await _launch(db, crew, run, scene.product_id)
    await _step(
        api,
        mailbox,
        status=Status.ANALYSIS,
        letters={K.ANALYSIS_CONFIRMATION_NEEDED: {first}},
        actor=product,
    )
    await analysis.cancel(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        run_id=run.id,
    )
    await db.commit()
    await mailbox.new()

    await longer(db, crew)
    run = await _by_plan(db, crew, settings)
    await _step(
        api,
        mailbox,
        status=Status.CONCLUSION_REVIEW,
        letters={K.CONCLUSION_REVIEW_NEEDED: {first}},
        actor=product,
    )
    await conclusion.send_back(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run.id,
        comment="Почему выборка меньше плановой?",
    )
    await db.commit()
    await _step(
        api,
        mailbox,
        status=Status.CONCLUSION_RETURNED,
        letters={K.CONCLUSION_RETURNED: {product}},
        actor=first,
    )
    run = await _by_plan(db, crew, settings)
    await _step(
        api,
        mailbox,
        status=Status.CONCLUSION_REVIEW,
        letters={K.CONCLUSION_REVIEW_NEEDED: {first}},
        actor=product,
    )
    await conclusion.approve(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run.id,
    )
    await db.commit()
    await _step(
        api,
        mailbox,
        status=Status.CONCLUDED,
        letters={K.CONCLUSION_APPROVED: {product}},
        actor=first,
    )
    await sign_in(api, product)
    decided = await api.post(
        f"{crew.url}/decision",
        json={"run_id": str(run.id), "kind": "no_ship", "reason": "Эффекта нет"},
        headers=csrf(api),
    )
    assert decided.status_code == 201, decided.text
    await _step(
        api,
        mailbox,
        status=Status.DECIDED,
        letters={K.TEST_DECIDED: {first}},
        actor=product,
    )

    # Никого со стороны: ни аналитика другой команды, ни чужой компании.
    everyone = {
        row.user_id
        for row in await db.scalars(
            select(Notification).where(Notification.payload["test_id"].astext == str(scene.test_id))
        )
    }
    assert everyone <= {product.id, first.id, second.id}


# --- «Метрике нужна проверка» ------------------------------------------------------------


async def _metric_letters(db: AsyncSession, crew: Crew) -> dict[uuid.UUID, str]:
    rows = await db.scalars(select(Notification).where(Notification.kind == K.METRIC_CHECK_NEEDED))
    return {row.user_id: row.locale for row in rows if row.company_id == crew.scene.company_id}


async def test_new_metric_sql_tells_the_other_analysts_in_their_language(
    api: AsyncClient, db: AsyncSession, crew: Crew
) -> None:
    await db.execute(update(User).where(User.id == crew.second.id).values(locale=Locale.EN))
    await db.commit()
    await sign_in(api, crew.first)
    response = await api.post(
        f"/api/v1/catalog/metrics/{crew.scene.metric_id}/versions",
        json={
            "sql": "SELECT user_id AS unit_id, 1 AS value FROM shop.orders",
            "dialect": "postgres",
        },
        headers=csrf(api),
    )
    assert response.status_code == 201, response.text

    # Аналитики компании, кроме написавшего; владельцу и продакту — нет.
    letters = await _metric_letters(db, crew)
    assert letters == {crew.second.id: "en", crew.other_team.id: "ru"}
    # В чужой компании никто ничего не получил.
    foreign = await db.scalars(
        select(Notification.id).where(Notification.company_id != crew.scene.company_id)
    )
    assert crew.stranger.id not in {row for row in foreign}


async def test_a_proposed_metric_tells_every_analyst(
    api: AsyncClient, db: AsyncSession, crew: Crew
) -> None:
    await sign_in(api, crew.product)
    response = await api.post(
        "/api/v1/catalog/metrics",
        json={
            "name": "Средний чек",
            "aliases": [],
            "definition": "Выручка на заказ",
            "unit": "order",
            "metric_type": "mean",
            "direction": "up",
        },
        headers=csrf(api),
    )
    assert response.status_code == 201, response.text
    assert set(await _metric_letters(db, crew)) == {
        crew.first.id,
        crew.second.id,
        crew.other_team.id,
    }
    # Метрику, которую завёл сам аналитик, проверять некому сообщать.
    await sign_in(api, crew.first)
    response = await api.post(
        "/api/v1/catalog/metrics",
        json={
            "name": "Доля возвратов",
            "aliases": [],
            "definition": "Возвраты к заказам",
            "unit": "order",
            "metric_type": "proportion",
            "direction": "down",
        },
        headers=csrf(api),
    )
    assert response.status_code == 201, response.text
    assert len(await _metric_letters(db, crew)) == 3
