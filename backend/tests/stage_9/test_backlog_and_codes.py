"""Бэклог, номера тестов и «новый тест» с разговора (замечания 2026-12-23).

Номер (GR-001) получает тест, а не идея, и навсегда: на него ссылаются письма.
Идею можно отклонить с причиной. Новый тест начинается с рассказа, а форму
заполняет ассистент — полной она обязана быть только к отправке на проверку.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest
from alembic import command
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import (
    TEST_DATABASE_URL,
    MakeCompany,
    MakeUser,
    alembic_config,
    csrf,
    drop_database,
    recreate_database,
)
from tests.stage_4.conftest import Fixture, in_design, make_test, people, sign_in
from verdict.core.errors import ConflictError
from verdict.modules.assistant import design, prompt
from verdict.modules.assistant.loop import _question_text
from verdict.modules.assistant.tools import ToolCallContext
from verdict.modules.catalog import service as catalog
from verdict.modules.org import service as org
from verdict.modules.org import team_key
from verdict.modules.org.models import Role
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import Message, MessageRole
from verdict.modules.tests.models import TestStatus as Status

__all__ = ["people"]

pytestmark = pytest.mark.stage_9

API = "/api/v1"


async def post(api: AsyncClient, path: str, body: dict[str, Any] | None = None) -> Any:
    return await api.post(f"{API}{path}", json=body, headers=csrf(api))


async def idea(api: AsyncClient, people: Fixture, name: str = "Идея про онбординг") -> str:
    response = await post(api, "/tests/backlog", {"name": name, "team_id": str(people.team_id)})
    assert response.status_code == 201, response.text
    assert response.json()["code"] is None
    return str(response.json()["id"])


# --- сокращение команды -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "taken", "expected"),
    [
        ("Growth", (), "GR"),
        ("Marketing", (), "MK"),
        ("Маркетинг", (), "MK"),
        ("Рост", (), "RS"),
        ("Growth", ("GR",), "GW"),
        ("Customer Success", (), "CS"),
        ("42", (), "TM"),
    ],
)
def test_key_is_suggested_from_the_name(name: str, taken: tuple[str, ...], expected: str) -> None:
    assert team_key.suggest(name, taken) == expected


def test_key_is_found_even_when_the_letters_run_out() -> None:
    taken: set[str] = set()
    for _ in range(60):
        taken.add(team_key.suggest("Growth", taken))
    assert len(taken) == 60


async def test_team_key_is_edited_and_stays_unique(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.owner)
    created = await post(api, "/teams", {"name": "Growth"})
    assert created.json()["key"] == "GR"

    taken = await post(api, "/teams", {"name": "Другая", "key": "gr"})
    assert (taken.status_code, taken.json()["code"]) == (409, "team_key_taken")
    invalid = await post(api, "/teams", {"name": "Другая", "key": "Г1"})
    assert invalid.json()["code"] == "team_key_invalid"

    path = f"{API}/teams/{created.json()['id']}"
    response = await api.patch(path, json={"key": "grw"}, headers=csrf(api))
    assert response.status_code == 204, response.text
    assert (await api.get(path)).json()["key"] == "GRW"


# --- номера -----------------------------------------------------------------------------


async def test_numbers_grow_within_the_team(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.owner)
    first = await in_design(api, people)
    second = await in_design(api, people)
    other = await in_design(api, people, team_id=str(people.other_team_id))

    assert [first["code"], second["code"]] == ["RS-001", "RS-002"]
    assert other["code"].endswith("-001")
    assert not other["code"].startswith("RS")

    board = (await api.get(f"{API}/tests")).json()
    codes = {card["code"] for column in board["columns"] for card in column["tests"]}
    assert codes == {"RS-001", "RS-002", other["code"]}


async def test_the_number_never_changes(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    """Вернули в бэклог, сменили сокращение, взяли снова — номер прежний."""
    await sign_in(api, people.owner)
    test = await in_design(api, people)
    assert (await post(api, f"/tests/{test['id']}/backlog")).json()["code"] == "RS-001"
    await api.patch(f"{API}/teams/{people.team_id}", json={"key": "GRO"}, headers=csrf(api))

    assert (await post(api, f"/tests/{test['id']}/design")).json()["code"] == "RS-001"
    assert (await in_design(api, people))["code"] == "GRO-001"


async def test_a_deleted_number_is_not_reused(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.owner)
    test = await in_design(api, people)
    deleted = await api.delete(f"{API}/tests/{test['id']}", headers=csrf(api))
    assert deleted.status_code == 204, deleted.text

    assert (await in_design(api, people))["code"] == "RS-002"


def test_the_migration_numbers_existing_tests() -> None:
    url = f"{TEST_DATABASE_URL}_codes"
    recreate_database(url)
    try:
        command.upgrade(alembic_config(url), "0028")
        company = uuid.uuid4()
        teams = [uuid.uuid4(), uuid.uuid4()]
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(
                "INSERT INTO company (id, name, status) VALUES (%s, 'Acme', 'active')", [company]
            )
            for team, name in zip(teams, ("Growth", "Гринд"), strict=True):
                conn.execute(
                    "INSERT INTO team (id, company_id, name) VALUES (%s, %s, %s)",
                    [team, company, name],
                )
            rows = [("design", 2), ("backlog", 1), ("running", 1)]
            for status, day in rows:
                conn.execute(
                    "INSERT INTO test (id, company_id, team_id, name, status, platform, created_at)"
                    " VALUES (%s, %s, %s, %s, %s, 'web', make_date(2026, 1, %s))",
                    [uuid.uuid4(), company, teams[0], status, status, day],
                )
        command.upgrade(alembic_config(url), "head")
        with psycopg.connect(url) as conn:
            keys = [row[0] for row in conn.execute("SELECT key FROM team ORDER BY created_at")]
            numbers: dict[str, int | None] = dict(
                conn.execute("SELECT name, number FROM test").fetchall()
            )
        assert keys[0] == "GR"
        assert len(set(keys)) == 2
        assert numbers == {"running": 1, "design": 2, "backlog": None}
        command.downgrade(alembic_config(url), "0028")
    finally:
        drop_database(url)


# --- идеи -------------------------------------------------------------------------------


async def test_an_idea_is_rejected_with_a_reason_and_restored(
    api: AsyncClient, people: Fixture
) -> None:
    await sign_in(api, people.product)
    idea_id = await idea(api, people)

    empty = await post(api, f"/tests/{idea_id}/reject", {"reason": "  "})
    assert (empty.status_code, empty.json()["code"]) == (409, "idea_reason_required")

    rejected = await post(api, f"/tests/{idea_id}/reject", {"reason": "Мало трафика"})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["rejected_reason"] == "Мало трафика"
    assert rejected.json()["can_edit"] is False

    # Отклонённую не обсуждают и не берут в тест, пока не вернут.
    for path, body in (("design", None), ("messages", {"text": "А если?"})):
        refused = await post(api, f"/tests/{idea_id}/{path}", body)
        assert (refused.status_code, refused.json()["code"]) == (409, "idea_rejected")

    restored = await post(api, f"/tests/{idea_id}/restore")
    assert restored.json()["rejected_at"] is None
    assert (await post(api, f"/tests/{idea_id}/design")).status_code == 200


async def test_only_a_backlog_idea_is_rejected(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)
    refused = await post(api, f"/tests/{test['id']}/reject", {"reason": "Передумали"})
    assert (refused.status_code, refused.json()["code"]) == (409, "idea_not_in_backlog")


async def test_the_author_discusses_the_idea(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    idea_id = await idea(api, people)
    said = await post(api, f"/tests/{idea_id}/messages", {"text": "Стоит ли проверять?"})
    assert said.status_code == 201, said.text


async def test_ideas_are_closed_to_others(
    api: AsyncClient, people: Fixture, make_company: MakeCompany, make_user: MakeUser
) -> None:
    await sign_in(api, people.product)
    idea_id = await idea(api, people)
    stranger = await make_user(company_id=(await make_company()).company.id, role=Role.OWNER)

    actions = [("reject", {"reason": "Нет"}), ("restore", None)]
    for user, status in ((people.analyst, 403), (stranger, 404)):
        await sign_in(api, user)
        for action, body in actions:
            response = await post(api, f"/tests/{idea_id}/{action}", body)
            assert response.status_code == status, (action, response.text)

    api.cookies.clear()
    for action, body in actions:
        response = await api.post(f"{API}/tests/{idea_id}/{action}", json=body)
        assert response.status_code in (401, 403)


# --- новый тест с разговора ---------------------------------------------------------------


@pytest.mark.parametrize("role", ["owner", "analyst", "product"])
async def test_a_new_test_starts_with_the_story(
    api: AsyncClient, db: AsyncSession, people: Fixture, role: str
) -> None:
    await sign_in(api, getattr(people, role))
    story = "Хотим показать корзину на одном экране с оплатой. " * 4

    started = await post(api, "/tests/start", {"team_id": str(people.team_id), "text": story})

    assert started.status_code == 201, started.text
    test = (await api.get(f"{API}/tests/{started.json()['id']}")).json()
    assert (test["status"], test["code"]) == (Status.DESIGN, "RS-001")
    # Название рабочее, из начала рассказа, — ассистент заменит его своим.
    assert test["name"].startswith("Хотим показать корзину")
    assert len(test["name"]) <= tests.WORKING_NAME + 1
    messages = list(
        await db.scalars(select(Message).where(Message.test_id == uuid.UUID(test["id"])))
    )
    assert [(m.role, m.text) for m in messages] == [(MessageRole.USER, story.strip())]


async def test_the_same_story_twice_makes_two_tests(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    body = {"team_id": str(people.team_id), "text": "Зелёная кнопка"}
    names = []
    for _ in range(2):
        started = await post(api, "/tests/start", body)
        names.append((await api.get(f"{API}/tests/{started.json()['id']}")).json()["name"])
    assert names == ["Зелёная кнопка", "Зелёная кнопка (2)"]


async def test_a_story_needs_words_a_session_and_own_team(
    api: AsyncClient, people: Fixture, make_company: MakeCompany, make_user: MakeUser
) -> None:
    body = {"team_id": str(people.team_id), "text": "Идея"}
    assert (await api.post(f"{API}/tests/start", json=body)).status_code in (401, 403)

    await sign_in(api, people.product)
    assert (await post(api, "/tests/start", {**body, "text": "   "})).status_code == 422

    stranger = await make_user(company_id=(await make_company()).company.id, role=Role.OWNER)
    await sign_in(api, stranger)
    assert (await post(api, "/tests/start", body)).status_code == 404


async def test_the_assistant_fills_the_form(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.product)
    body = {"team_id": str(people.team_id), "text": "Зелёная кнопка"}
    test_id = uuid.UUID((await post(api, "/tests/start", body)).json()["id"])
    context = ToolCallContext(
        company_id=people.company_id, test_id=test_id, actor_id=people.product.id
    )

    saved = json.loads(
        await design.update_test_form(
            db, context, {"name": "Кнопка оплаты", "change": "Кнопка зелёная", "status": "running"}
        )
    )
    assert saved["saved"] == ["change", "name"]
    assert saved["missing_form"] == ["hypothesis", "primary_metric_id"]
    assert "primary_metric_id" in saved["missing_for_estimate"]

    saved = json.loads(
        await design.update_test_form(
            db,
            context,
            {"hypothesis": "Заметнее", "primary_metric_id": str(people.metric_id)},
        )
    )
    assert saved["missing_form"] == []
    # Метрика — доля: разброс для неё не нужен.
    assert saved["missing_for_estimate"] == ["baseline_value", "expected_effect", "units_per_day"]
    test = await tests.get_test(db, company_id=people.company_id, test_id=test_id)
    assert (test.name, test.change, test.status) == ("Кнопка оплаты", "Кнопка зелёная", "design")

    with pytest.raises(ConflictError) as failure:
        await design.update_test_form(db, context, {"platform": "утюг"})
    assert failure.value.code == "plan_field_invalid"

    for field, value in (("baseline_value", 0.12), ("expected_effect", 0.05)):
        answer = json.loads(
            await design.update_plan_field(db, context, {"field": field, "value": value})
        )
    assert answer["missing_for_estimate"] == ["units_per_day"]


async def test_the_assistant_cannot_edit_someone_elses_test(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.product)
    test = await make_test(api, people)
    context = ToolCallContext(
        company_id=people.company_id, test_id=uuid.UUID(test["id"]), actor_id=people.analyst.id
    )
    with pytest.raises(Exception, match="test_not_author"):
        await design.update_test_form(db, context, {"name": "Чужое"})


def test_prompts_differ_by_stage() -> None:
    common: dict[str, Any] = {"locale": "ru", "plan": None, "test": {"name": "Идея"}}
    backlog = prompt.build(**common, stage=prompt.Stage.BACKLOG)
    in_work = prompt.build(
        **common,
        stage=prompt.Stage.DESIGN,
        gaps=prompt.Gaps(form=["hypothesis"], estimate=["units_per_day"]),
    )
    assert "worth testing" in backlog.replace("\n", " ")
    assert "still needs: units_per_day" in in_work
    assert "still lacks: hypothesis" in in_work
    assert "Questions for the analyst go" in in_work


@pytest.mark.parametrize(
    ("preamble", "question", "expected"),
    [
        ("Сохранил.", "Сколько посетителей в день?", "Сохранил.\n\nСколько посетителей в день?"),
        # Модель часто пишет вопрос дважды: текстом и в вызове инструмента.
        (
            "Принято. Сколько посетителей?",
            "Сколько посетителей в день?",
            "Сколько посетителей в день?",
        ),
        ("", "Сколько?", "Сколько?"),
        ("Сколько?", "", "Сколько?"),
    ],
)
def test_the_question_is_not_repeated(preamble: str, question: str, expected: str) -> None:
    assert _question_text(preamble, question) == expected


# --- контекст компании ----------------------------------------------------------------------


async def test_context_sections_are_saved_and_empty_ones_stay_out_of_the_prompt(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.owner)
    sections = {"business": "Доставка еды", "glossary": "GMV — оборот до скидок"}
    saved = await api.put(f"{API}/company/context", json=sections, headers=csrf(api))
    assert saved.status_code in (200, 204), saved.text
    context = (await api.get(f"{API}/company")).json()["context"]
    assert {name for name, text in context.items() if text} == set(sections)
    assert set(context) >= {"audience", "funnel", "goals", "test_rules", "seasonality"}

    from verdict.modules.assistant import service as assistant

    test = await in_design(api, people)
    company = await org.get_company(db, people.company_id)
    assert company is not None
    built = await assistant.build_prompt(
        db,
        test=await tests.get_test(db, company_id=people.company_id, test_id=uuid.UUID(test["id"])),
        locale="ru",
    )
    assert "GMV" in built
    assert "seasonality" not in built


# --- что нашёл разговор с живой моделью -------------------------------------------------------


@pytest.mark.parametrize(
    "query", ["конверсия заказов", "заказ конверсия", "Конверсия", "доля пользователей"]
)
async def test_metrics_are_found_by_words_in_any_form(
    db: AsyncSession, people: Fixture, query: str
) -> None:
    found = await catalog.search_metrics(db, company_id=people.company_id, query=query)
    assert [metric.id for metric, _ in found] == [people.metric_id]


async def test_an_unknown_word_returns_the_whole_catalog(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    """«Покупка» в каталоге не записана: выбирает модель, а не поиск."""
    assert await catalog.search_metrics(db, company_id=people.company_id, query="покупка") == []
    await sign_in(api, people.product)
    test = await in_design(api, people)
    context = ToolCallContext(
        company_id=people.company_id, test_id=uuid.UUID(test["id"]), actor_id=people.product.id
    )
    found = json.loads(await design.search_metrics(db, context, {"query": "покупка"}))
    assert [metric["id"] for metric in found] == [str(people.metric_id)]


async def test_answers_given_as_lists_become_readable(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)
    context = ToolCallContext(
        company_id=people.company_id, test_id=uuid.UUID(test["id"]), actor_id=people.product.id
    )
    for field, value in (
        ("variants", [{"name": "control"}, {"name": "treatment"}]),
        ("guardrails", ["Отмены", "Средний чек"]),
        ("exclusions", []),
    ):
        await design.update_plan_field(db, context, {"field": field, "value": value})
    version = await tests.latest_plan_version(
        db, company_id=people.company_id, test_id=uuid.UUID(test["id"])
    )
    assert version is not None
    assert version.answers == {
        "variants": 2,
        "guardrails": "Отмены; Средний чек",
        "exclusions": "нет",
    }
    assert tests.missing_answers(version) == ["expected_effect", "randomization_unit"]
