"""Инструменты агента: схема, каталог, запросы к витрине, расчёт, план (tech-spec 5.2).

Запросы идут на демо-витрину из `deploy/compose.test.yml` — ту же, на которой
проверялся каталог этапа 3. Главное, что здесь проверяется, — правило раздела
9: наружу уходят схема, SQL и агрегаты, строки ответа не уходят никогда.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany
from tests.stage_3.conftest import demo_connection
from tests.stage_4.test_assistant_loop import make_design_test
from verdict.config import Settings
from verdict.core.errors import ConflictError
from verdict.modules.assistant import design
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.tools import ASK_USER, ToolCallContext
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft, SqlDraft
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.warehouse import runner as warehouse_runner
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import QueryStatus
from verdict.modules.warehouse.service import TableChoice

pytestmark = pytest.mark.stage_4


def payload(answer: str) -> Any:
    return json.loads(answer)


def context_of(company_id: uuid.UUID, test_id: uuid.UUID, actor_id: uuid.UUID) -> ToolCallContext:
    return ToolCallContext(company_id=company_id, test_id=test_id, actor_id=actor_id, locale="ru")


async def test_get_schema_shows_only_visible_tables_without_excluded_columns(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    connection = await demo_connection(db, settings, company_id)
    # Почта и телефон покупателя закрыты: их не должно быть даже в схеме.
    await warehouse.set_visible_tables(
        db,
        company_id=company_id,
        actor_id=actor_id,
        connection_id=connection.id,
        tables=[
            TableChoice("shop", "orders"),
            TableChoice("shop", "users", ("email", "phone")),
        ],
    )
    await db.commit()

    answer = payload(
        await design.get_schema(
            db,
            context_of(company_id, test_id, actor_id),
            {"tables": ["shop.orders", "shop.users", "shop.experiment_assignment"]},
            settings=settings,
        )
    )

    tables = {table["table"]: table for table in answer["tables"]}
    assert set(tables) == {"shop.orders", "shop.users"}
    assert answer["not_visible"] == ["shop.experiment_assignment"]
    columns = {column["name"] for column in tables["shop.users"]["columns"]}
    assert columns == {"id", "country", "created_at"}
    assert tables["shop.orders"]["comment"] == "Заказы"


async def test_get_schema_says_when_there_is_no_connection(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Особое состояние S8: подключения нет — это ответ, а не отказ инструмента."""
    company_id, test_id, actor_id = await make_design_test(db, make_company)

    answer = await design.get_schema(
        db,
        context_of(company_id, test_id, actor_id),
        {"tables": ["shop.orders"]},
        settings=settings,
    )

    assert "no active warehouse connection" in answer


async def test_search_metrics_finds_by_alias_and_brings_the_sql(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    connection = await demo_connection(db, settings, company_id)
    metric = await catalog.create_metric(
        db,
        company_id=company_id,
        actor_id=actor_id,
        draft=MetricDraft(
            name="Конверсия в заказ",
            aliases=["CR", "конверсия чекаута"],
            unit=MetricUnit.USER,
            metric_type=MetricType.PROPORTION,
            direction=MetricDirection.UP,
            definition="Доля пользователей с оплаченным заказом",
        ),
    )
    await catalog.add_metric_version(
        db,
        company_id=company_id,
        actor_id=actor_id,
        metric_id=metric.id,
        draft=SqlDraft(
            sql=(
                "SELECT user_id AS unit_id, 1 AS value FROM shop.orders "
                "WHERE created_at >= {start} GROUP BY user_id"
            ),
            connection_id=connection.id,
        ),
    )
    await db.commit()

    found = payload(
        await design.search_metrics(
            db, context_of(company_id, test_id, actor_id), {"query": "чекаута"}
        )
    )

    assert [item["name"] for item in found] == ["Конверсия в заказ"]
    assert "shop.orders" in found[0]["sql"]
    assert found[0]["metric_type"] == MetricType.PROPORTION
    assert found[0]["sql_verified"] is False


async def test_search_query_examples_brings_the_library_sql(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    connection = await demo_connection(db, settings, company_id)
    await catalog.create_example(
        db,
        company_id=company_id,
        actor_id=actor_id,
        title="Базовая конверсия за период",
        connection_id=connection.id,
        when_to_use="Когда нужна база для предрасчёта",
        sql="SELECT count(*) AS units FROM shop.orders WHERE created_at >= {start}",
    )
    await db.commit()

    found = payload(
        await design.search_query_examples(
            db, context_of(company_id, test_id, actor_id), {"query": "конверсия"}
        )
    )

    assert [item["title"] for item in found] == ["Базовая конверсия за период"]
    assert found[0]["when_to_use"] == "Когда нужна база для предрасчёта"
    assert found[0]["tables"] == ["shop.orders"]


async def test_similar_tests_are_found_but_never_written_into_the_plan(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """H2–H4: прошлый тест подсказывает, но его эффект в план не попадает."""
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    test = await tests.get_test(db, company_id=company_id, test_id=test_id)

    earlier = await tests.create_test(
        db,
        company_id=company_id,
        actor_id=actor_id,
        draft=tests.TestDraft(
            name="Прошлый тест кнопки",
            team_id=test.team_id,
            change="Кнопка была синей",
            hypothesis="Синяя заметнее",
            primary_metric_id=test.primary_metric_id,
        ),
        status=Status.DESIGN,
    )
    await tests.update_plan_fields(
        db,
        company_id=company_id,
        actor_id=actor_id,
        test_id=earlier.id,
        fields={},
        answers={"expected_effect": 0.03},
    )
    earlier.status = Status.CONCLUDED
    await db.commit()

    found = payload(
        await design.find_similar_tests(db, context_of(company_id, test_id, actor_id), {})
    )

    assert [item["name"] for item in found] == ["Прошлый тест кнопки"]
    assert found[0]["same_metric"] is True
    assert found[0]["expected_effect"] == 0.03
    # В плане нашего теста по-прежнему пусто: подставляет значения человек.
    latest = await tests.latest_plan_version(db, company_id=company_id, test_id=test_id)
    assert latest is None


async def test_propose_sql_refuses_what_the_guard_refuses(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    await demo_connection(db, settings, company_id)

    answer = payload(
        await design.propose_sql(
            db,
            context_of(company_id, test_id, actor_id),
            {"sql": "DELETE FROM shop.orders"},
            settings=settings,
        )
    )

    assert answer["status"] == "refused"
    assert answer["error"]


async def test_propose_sql_estimates_without_running(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    await demo_connection(db, settings, company_id)

    answer = payload(
        await design.propose_sql(
            db,
            context_of(company_id, test_id, actor_id),
            {"sql": "SELECT count(*) AS units FROM shop.orders"},
            settings=settings,
        )
    )

    assert answer["status"] == "ok"
    assert answer["over_limit"] is False
    # Запрос остался оценённым: до витрины он не дошёл.
    assert answer["sql"].lower().startswith("select")


async def test_run_query_returns_aggregates_and_no_rows(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    await demo_connection(db, settings, company_id)

    answer = payload(
        await design.run_query(
            db,
            context_of(company_id, test_id, actor_id),
            {
                "sql": (
                    "SELECT count(*) AS units, "
                    "count(*) FILTER (WHERE status = 'paid') AS numerator, "
                    "count(*) AS denominator FROM shop.orders"
                ),
                "purpose": "базовая конверсия",
            },
            settings=settings,
        )
    )

    assert answer["status"] == "done"
    assert answer["aggregates"]["units"] == 5000
    assert answer["aggregates"]["rows"] == 1
    # Форма ответа — имена и типы колонок, без значений (ТЗ 9).
    assert [column["name"] for column in answer["shape"]["columns"]] == [
        "units",
        "numerator",
        "denominator",
    ]
    # Запрос записан в журнал хранилища как выполненный ассистентом.
    run = await warehouse_runner.get_run(
        db, company_id=company_id, run_id=uuid.UUID(answer["run_id"])
    )
    assert run.status == QueryStatus.DONE
    assert run.source == "assistant"


async def test_run_query_above_the_limit_waits_for_a_person(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Правило 15.1: дороже лимита — решает человек, а не модель."""
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    await demo_connection(db, settings, company_id)
    limits = await warehouse.limits(db, company_id)
    limits.max_scanned_rows = 10
    await db.commit()

    answer = payload(
        await design.run_query(
            db,
            context_of(company_id, test_id, actor_id),
            {"sql": "SELECT id FROM shop.orders"},
            settings=settings,
        )
    )

    assert answer["status"] == "needs_confirmation"
    run = await warehouse_runner.get_run(
        db, company_id=company_id, run_id=uuid.UUID(answer["run_id"])
    )
    assert run.status == QueryStatus.NEEDS_CONFIRMATION


async def test_compute_power_returns_the_numbers_of_the_code(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)

    answer = payload(
        await design.compute_power(
            db,
            context_of(company_id, test_id, actor_id),
            {"baseline_value": 0.1, "effect": 0.1, "units_per_day": 2000},
        )
    )

    assert answer["metric_type"] == MetricType.PROPORTION
    assert answer["sample_per_group"] > 0
    assert answer["days"] is not None
    assert answer["power"] == 0.8


async def test_update_plan_field_creates_the_next_version(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)
    context = context_of(company_id, test_id, actor_id)

    first = payload(await design.update_plan_field(db, context, {"field": "variants", "value": 2}))
    second = payload(
        await design.update_plan_field(db, context, {"field": "expected_effect", "value": 0.05})
    )

    assert first["kind"] == "answer"  # variants — обязательный ответ
    assert second["plan_version"] == first["plan_version"] + 1
    assert "expected_effect" not in second["missing_answers"]
    latest = await tests.latest_plan_version(db, company_id=company_id, test_id=test_id)
    assert latest is not None
    assert latest.answers["variants"] == 2
    assert latest.answers["expected_effect"] == 0.05


async def test_update_plan_field_needs_a_field_name(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    company_id, test_id, actor_id = await make_design_test(db, make_company)

    with pytest.raises(ConflictError):
        await design.update_plan_field(
            db, context_of(company_id, test_id, actor_id), {"field": " ", "value": 1}
        )


async def test_the_plan_tool_is_absent_outside_design(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Набор собирается по статусу: в бэклоге плана ещё нет (раздел 5)."""
    created = await make_company()
    from tests.stage_4.test_tests_model import full_draft

    draft = await full_draft(db, created.company.id, created.owner.id)
    backlog = await tests.create_test(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=draft
    )
    await db.commit()

    names = {spec.name for spec in assistant.build_toolbox(backlog, settings=settings).specs}

    # Идею обсуждают: каталог, прошлые тесты и сама форма — без плана и витрины.
    assert names == {"search_metrics", "find_similar_tests", "update_test_form"}
    assert ASK_USER not in names  # его добавляет цикл, а не набор


async def test_rows_of_data_never_leave_the_tool(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    make_company: MakeCompany,
) -> None:
    """Контрольный набор этапа: в модель уходят агрегаты, не строки (ТЗ 9).

    Запрос нарочно просит сами значения — почту покупателей. Инструмент
    выполняет его, считает агрегаты и отдаёт модели форму ответа: ни одной
    строки в ответе инструмента нет, и сторож фиктивного провайдера это
    подтверждает на следующем же вызове модели.
    """
    from verdict.modules.assistant import loop
    from verdict.modules.llm.fake import FakeProvider
    from verdict.modules.llm.schemas import LLMResponse, TextBlock, ToolUseBlock, Usage
    from verdict.modules.llm.service import LLMClient

    company_id, test_id, actor_id = await make_design_test(db, make_company)
    connection = await demo_connection(db, settings, company_id)
    await warehouse.set_visible_tables(
        db,
        company_id=company_id,
        actor_id=actor_id,
        connection_id=connection.id,
        tables=[TableChoice("shop", "users")],
    )
    await db.commit()

    answer = payload(
        await design.run_query(
            db,
            context_of(company_id, test_id, actor_id),
            {"sql": "SELECT email FROM shop.users ORDER BY id LIMIT 3"},
            settings=settings,
        )
    )
    assert answer["status"] == "done"
    assert "user1@example.test" not in json.dumps(answer, ensure_ascii=False)

    # Те же значения запрещены в запросах к модели: шаг с результатом
    # инструмента должен пройти сторожа.
    provider = FakeProvider(
        [
            LLMResponse(
                model="fake-model",
                content=[
                    ToolUseBlock(
                        id="run_1",
                        name="run_query",
                        input={"sql": "SELECT email FROM shop.users ORDER BY id LIMIT 3"},
                    )
                ],
                stop_reason="tool_use",
                usage=Usage(input_tokens=100, output_tokens=20),
            ),
            LLMResponse(
                model="fake-model",
                content=[TextBlock(text="Строк не вижу, только агрегаты.")],
                usage=Usage(input_tokens=120, output_tokens=20),
            ),
        ],
        model="fake-model",
        forbidden=[
            "user1@example.test",
            "user2@example.test",
            "+10000000001",
        ],
    )

    result = await assistant.advance(
        db,
        sessions,
        request=assistant.StepRequest(
            company_id=company_id, test_id=test_id, actor_id=actor_id, locale="ru"
        ),
        settings=settings,
        client=LLMClient(provider, sessions),
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["run_query"]
