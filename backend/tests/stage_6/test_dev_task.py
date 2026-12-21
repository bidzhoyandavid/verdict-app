"""Задача на разработку (S16, N9): параметры из плана, текст, ассистент, письмо."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_4.conftest import sign_in
from tests.stage_4.test_assistant_loop import answer, calls, use
from tests.stage_5.test_review import Scene, add_member, add_sql
from tests.stage_5.test_review_api import Crew, ok, refused
from tests.stage_5.test_review_letters import read_letter, sent_to
from tests.stage_6.test_launch import build_approved, decide, request, start
from verdict.config import Settings
from verdict.core.errors import ConflictError, ForbiddenError
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.devtask import UPDATE_DEV_TASK
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.service import LLMClient
from verdict.modules.notify.mailer import MemoryMailer
from verdict.modules.notify.models import NotificationKind
from verdict.modules.org.models import Role
from verdict.modules.tests import devtask
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import DevTask, MessageRole

pytestmark = pytest.mark.stage_6

TEXT = {
    "flag_key": "green-button",
    "summary": "Зелёная кнопка в варианте B",
    "logging": "exposure: user_id, variant, ts",
    "acceptance": "Флаг выключается без релиза",
}


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    return await build_approved(db)


async def write(
    db: AsyncSession,
    scene: Scene,
    revision: int,
    fields: dict[str, str] | None = None,
    *,
    actor_id: uuid.UUID | None = None,
) -> DevTask:
    task = await devtask.save(
        db,
        company_id=scene.company_id,
        actor_id=actor_id or scene.product_id,
        test_id=scene.test_id,
        revision=revision,
        fields=fields or {},
    )
    await db.commit()
    return task


async def look(db: AsyncSession, scene: Scene) -> devtask.DevTaskView:
    test = await tests.get_test(db, company_id=scene.company_id, test_id=scene.test_id)
    return await devtask.view(db, test=test)


async def ask(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    scene: Scene,
    provider: FakeProvider,
    actor_id: uuid.UUID | None = None,
) -> None:
    who = actor_id or scene.product_id
    await assistant.send_message(
        db,
        company_id=scene.company_id,
        test_id=scene.test_id,
        actor_id=who,
        text="Собери задачу на разработку",
    )
    await assistant.advance(
        db,
        sessions,
        request=assistant.StepRequest(
            company_id=scene.company_id, test_id=scene.test_id, actor_id=who
        ),
        client=LLMClient(provider, sessions),
    )
    await db.commit()


# --- параметры ----------------------------------------------------------------------------


async def test_parameters_come_from_the_plan_in_force(db: AsyncSession, scene: Scene) -> None:
    await write(db, scene, 0, TEXT)
    before = await look(db, scene)
    assert before.outdated is False
    assert before.parameters["shares"] == [0.5, 0.5]
    assert before.parameters["randomization_unit"] == "user"
    assert before.parameters["duration_days"] == 14

    fields = {"duration_days": 21, "shares": [0.8, 0.2], "audience": "Только новые"}
    change = await request(db, scene, fields=fields)
    # Просьба ещё не план: разработке её не показываем.
    assert (await look(db, scene)).parameters == before.parameters

    await decide(db, scene, change, ok=True)
    after = await look(db, scene)
    assert {name: after.parameters[name] for name in fields} == fields
    assert after.outdated is True

    # Перечитали и оставили как есть — отметка снята.
    assert after.task is not None
    await write(db, scene, after.task.revision)
    assert (await look(db, scene)).outdated is False


# --- правка руками ------------------------------------------------------------------------


async def test_sections_are_edited_one_by_one(db: AsyncSession, scene: Scene) -> None:
    await write(db, scene, 0, TEXT)
    task = await write(db, scene, 1, {"summary": "Другая кнопка"})
    assert (task.summary, task.logging, task.revision) == ("Другая кнопка", TEXT["logging"], 2)


async def test_an_edit_over_someone_elses_text_is_refused(db: AsyncSession, scene: Scene) -> None:
    await write(db, scene, 0, TEXT)
    for revision in (0, 5):
        with pytest.raises(ConflictError) as failure:
            await write(db, scene, revision, {"summary": "Затру"})
        assert failure.value.code == "dev_task_stale"
        await db.rollback()


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"flag_key": "зелёная кнопка"}, "dev_task_bad_flag"),
        ({"summary": TEXT["summary"]}, "dev_task_unchanged"),
    ],
)
async def test_bad_edits_are_refused(
    db: AsyncSession, scene: Scene, fields: dict[str, str], code: str
) -> None:
    await write(db, scene, 0, TEXT)
    with pytest.raises(ConflictError) as failure:
        await write(db, scene, 1, fields)
    assert failure.value.code == code


async def test_the_task_closes_with_the_launch(db: AsyncSession, scene: Scene) -> None:
    await write(db, scene, 0, TEXT)
    await start(db, scene)
    with pytest.raises(ConflictError) as failure:
        await write(db, scene, 1, {"summary": "Поздно"})
    assert failure.value.code == "test_not_approved"


# --- письмо проверявшему ------------------------------------------------------------------


async def test_the_reviewer_hears_about_manual_edits_of_logging(
    db: AsyncSession, scene: Scene, mailer: MemoryMailer, settings: Settings
) -> None:
    kind = NotificationKind.DEV_TASK_EDITED
    await write(db, scene, 0, {"summary": "Кнопка", "flag_key": "b"})
    assert await sent_to(db, scene, kind) == set()
    # Сам себе аналитик не пишет.
    await write(db, scene, 1, {"logging": "exposure"}, actor_id=scene.first_id)
    assert await sent_to(db, scene, kind) == set()

    await write(db, scene, 2, {"logging": "exposure, order", "acceptance": "Флаг выключается"})
    assert await sent_to(db, scene, kind) == {scene.first_id}
    letter = await read_letter(db, scene, kind, mailer, settings)
    assert "Логирование, Критерии готовности" in letter.text


# --- ассистент ----------------------------------------------------------------------------


async def test_the_assistant_drafts_the_task_from_the_approved_plan(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], scene: Scene
) -> None:
    # Новый SQL метрики в каталоге на одобренный тест не влияет (15.2).
    await add_sql(db, scene, "select 'newer' as unit_id, 1 as value", verified=True)
    provider = FakeProvider(
        [calls(use("update_dev_task", revision=0, **TEXT)), answer("Готово, проверьте")]
    )
    await ask(db, sessions, scene, provider)

    found = await look(db, scene)
    assert found.task is not None
    assert {name: getattr(found.task, name) for name in TEXT} == TEXT
    # Черновик ассистента — не ручная правка: письма нет.
    assert await sent_to(db, scene, NotificationKind.DEV_TASK_EDITED) == set()

    first = provider.requests[0]
    assert {spec.name for spec in first.tools} == {
        "get_schema",
        "search_metrics",
        "update_dev_task",
        "ask_user",
    }
    assert "select 1" in first.system
    assert "newer" not in first.system
    assert "approved and frozen" in first.system
    assert "Still missing" not in first.system


async def test_the_assistant_does_not_overwrite_a_human_edit(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], scene: Scene
) -> None:
    await write(db, scene, 0, TEXT)
    provider = FakeProvider(
        [calls(use("update_dev_task", revision=0, summary="Затру")), answer("Не вышло")]
    )
    await ask(db, sessions, scene, provider)

    found = await look(db, scene)
    assert found.task is not None
    assert found.task.summary == TEXT["summary"]
    messages = await tests.list_messages(db, company_id=scene.company_id, test_id=scene.test_id)
    failed = [item for item in messages if item.role == MessageRole.TOOL]
    assert [(item.context["is_error"], item.text) for item in failed] == [
        (True, "The tool failed: dev_task_stale")
    ]


async def test_who_talks_about_the_task(db: AsyncSession, scene: Scene) -> None:
    other = await add_member(db, scene.company_id, scene.owner_id, Role.PRODUCT)
    await db.commit()

    async def say(actor_id: uuid.UUID) -> None:
        await assistant.send_message(
            db,
            company_id=scene.company_id,
            test_id=scene.test_id,
            actor_id=actor_id,
            text="Короче",
        )

    for actor_id in (scene.product_id, scene.second_id):
        await say(actor_id)
    with pytest.raises(ForbiddenError):
        await say(other)
    await start(db, scene)
    with pytest.raises(ConflictError) as failure:
        await say(scene.product_id)
    assert failure.value.code == "assistant_not_in_design"


# --- API ----------------------------------------------------------------------------------


async def test_the_task_over_the_api(api: AsyncClient, approved: Crew) -> None:
    await sign_in(api, approved.product)
    empty = await ok(api, approved, "GET", "/dev-task")
    assert (empty["revision"], empty["summary"], empty["can_edit"]) == (0, "", True)
    assert empty["parameters"]["duration_days"] == 14

    saved = await ok(api, approved, "PUT", "/dev-task", {"revision": 0, **TEXT})
    assert (saved["revision"], saved["logging"]) == (1, TEXT["logging"])
    stale: dict[str, Any] = {"revision": 0, "summary": "x"}
    assert await refused(api, approved, "PUT", "/dev-task", stale) == (409, "dev_task_stale")


async def test_before_the_approval_there_is_nothing_to_build(api: AsyncClient, crew: Crew) -> None:
    await sign_in(api, crew.product)
    found = await ok(api, crew, "GET", "/dev-task")
    assert (found["parameters"], found["can_edit"]) == (None, False)
    body = {"revision": 0, "summary": "x"}
    assert await refused(api, crew, "PUT", "/dev-task", body) == (409, "test_not_approved")


def test_the_prompt_never_lets_the_model_set_parameters() -> None:
    """Доли и срок ставит код: в инструменте для них нет полей."""
    fields = set(UPDATE_DEV_TASK.input_schema["properties"])
    assert fields == {"revision", *devtask.FIELDS}
