"""Эталонные диалоги дизайна: записанные ответы модели (tech-spec 5.5).

Здесь проверяется поведение ассистента целиком — от сообщения человека до
того, что он увидел в переписке. Записи лежат в `tests/golden/design`, а
ожидания — тут: это утверждения о нашем коде, и править их должен тот же
человек, который правит код.

Корпус — десять сценариев: они держат цикл, протокол инструментов и границы
(лимит шагов, лимит компании, отказ провайдера). Растить его дальше имеет смысл
не числом, а случаями из настоящих разговоров — выдуманные сценарии проверяют
нашу фантазию, а не продукт. Те же границы на живой модели проверяет
`verdict eval` (`tests/golden/live`).

Контрольный набор этапа: в запросах к модели нет строк данных и
идентификаторов — сторож `forbidden` фиктивного провайдера падает на них сам.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany
from tests.stage_4.test_assistant_loop import (
    make_design_test,
    schema_tool,
    settings_for,
)
from verdict.modules.assistant import loop
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.tools import ToolBox
from verdict.modules.llm.fake import FakeProvider
from verdict.modules.llm.service import LLMClient
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import MessageRole

pytestmark = pytest.mark.stage_4

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "design"


async def replay(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    *,
    scenario: str,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    author_id: uuid.UUID,
    says: list[str],
    toolbox: ToolBox | None = None,
    locale: str = "ru",
    forbidden: list[Any] | None = None,
    settings: Any = None,
    golden: Path = GOLDEN,
) -> list[loop.RunResult]:
    """Проиграть сценарий: человек пишет реплики по очереди, цикл отвечает.

    Провайдер один на весь сценарий: записанные ответы кончаются там же, где
    кончается разговор, — лишний вызов модели будет ошибкой, а не заглушкой.
    """
    provider = FakeProvider.from_file(
        golden / f"{scenario}.json", model="golden-model", forbidden=forbidden or []
    )
    client = LLMClient(provider, sessions)
    results: list[loop.RunResult] = []
    for text in says:
        await assistant.send_message(
            db, company_id=company_id, test_id=test_id, actor_id=author_id, text=text
        )
        results.append(
            await assistant.advance(
                db,
                sessions,
                request=assistant.StepRequest(
                    company_id=company_id,
                    test_id=test_id,
                    actor_id=author_id,
                    locale=locale,
                ),
                settings=settings or settings_for(),
                client=client,
                # toolbox=None — настоящий набор инструментов из статуса теста.
                toolbox=toolbox,
            )
        )
    assert provider.remaining == 0, "сценарий не доигран: остались записанные ответы"
    return results


async def test_the_assistant_asks_about_the_randomization_unit_and_goes_on(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Неясная единица рандомизации — вопрос, а не догадка (T5, раздел 8)."""
    company_id, test_id, author_id = await make_design_test(db, make_company)

    asked, answered = await replay(
        db,
        sessions,
        scenario="asks_randomization_unit",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Помоги с дизайном", "По пользователям"],
    )

    assert asked.outcome is loop.Outcome.QUESTION
    assert asked.question_field == "randomization_unit"
    assert answered.outcome is loop.Outcome.ANSWERED
    assert "пользователь" in answered.text


async def test_the_assistant_reads_the_schema_before_it_answers(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="reads_schema_before_answering",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Какая у нас базовая конверсия?"],
        toolbox=schema_tool(),
        # Значения строк демо-витрины и идентификаторы: ни одно не должно
        # оказаться в запросе к модели (ТЗ 9).
        forbidden=[
            str(test_id),
            str(author_id),
            str(company_id),
            "a3f1c0de-7f1e-4f2b-9a44-0d2b0c8f1e77",
            "customer-91823",
        ],
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["get_schema"]
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert [MessageRole(message.role) for message in messages] == [
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL,
        MessageRole.ASSISTANT,
    ]


async def test_a_closed_table_turns_into_a_question_not_a_guess(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Инструмент отказал — ассистент спрашивает, а не выбирает таблицу наугад."""
    from verdict.core.errors import ForbiddenError

    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="recovers_from_a_tool_error",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Посчитай базовую конверсию"],
        toolbox=schema_tool(fail=ForbiddenError("table_not_visible")),
    )

    assert result.outcome is loop.Outcome.QUESTION
    assert "shop.secret" in result.text
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    [failed] = [message for message in messages if message.context.get("is_error")]
    assert "table_not_visible" in failed.text


async def test_the_assistant_answers_in_the_user_language(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="answers_in_english",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Help me size this test"],
        locale="en",
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert "expected effect" in result.text


async def test_an_overloaded_provider_is_visible_to_the_person(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Отказ провайдера — сообщение в чате: ассистент замолчал не просто так."""
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="provider_is_overloaded",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Начнём"],
    )

    assert result.outcome is loop.Outcome.FAILED
    assert result.error_code == "llm_overloaded"
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["kind"] == "error"


async def test_the_assistant_plans_from_the_catalog_and_the_code(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Any,
    make_company: MakeCompany,
) -> None:
    """Метрика из каталога, числа от кода, поле плана — с ведома человека."""
    from tests.stage_3.conftest import demo_connection
    from verdict.modules.catalog import service as catalog
    from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
    from verdict.modules.catalog.service import MetricDraft

    company_id, test_id, author_id = await make_design_test(db, make_company)
    connection = await demo_connection(db, settings, company_id)
    await catalog.create_metric(
        db,
        company_id=company_id,
        actor_id=author_id,
        draft=MetricDraft(
            name="Конверсия в заказ",
            aliases=["CR"],
            unit=MetricUnit.USER,
            metric_type=MetricType.PROPORTION,
            direction=MetricDirection.UP,
            definition="Доля пользователей с заказом",
        ),
    )
    await db.commit()
    assert connection.status == "active"

    [result] = await replay(
        db,
        sessions,
        scenario="plans_from_the_catalog",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Ожидаю рост конверсии процентов на десять"],
        toolbox=None,
        settings=settings,
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["search_metrics", "compute_power", "update_plan_field"]
    version = await tests.latest_plan_version(db, company_id=company_id, test_id=test_id)
    assert version is not None
    assert version.answers["expected_effect"] == 0.1


async def test_a_query_above_the_limit_is_handed_to_the_person(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Any,
    make_company: MakeCompany,
) -> None:
    """Правило 15.1: модель не обходит лимит, она говорит о нём продакту."""
    from tests.stage_3.conftest import demo_connection
    from verdict.modules.warehouse import service as warehouse

    company_id, test_id, author_id = await make_design_test(db, make_company)
    await demo_connection(db, settings, company_id)
    limits = await warehouse.limits(db, company_id)
    limits.max_scanned_rows = 10
    await db.commit()

    [result] = await replay(
        db,
        sessions,
        scenario="stops_at_the_company_limit",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Покажи заказы"],
        toolbox=None,
        settings=settings,
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert "подтвердить" in result.text


async def test_only_aggregates_leave_the_warehouse(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Any,
    make_company: MakeCompany,
) -> None:
    """Контрольный набор этапа: строк данных в переписке и в запросах нет (ТЗ 9)."""
    from tests.stage_3.conftest import demo_connection

    company_id, test_id, author_id = await make_design_test(db, make_company)
    await demo_connection(db, settings, company_id)
    await db.commit()

    [result] = await replay(
        db,
        sessions,
        scenario="aggregates_only_leave_the_warehouse",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Посчитай базовое значение по заказам"],
        toolbox=None,
        settings=settings,
        # Значения демо-витрины: ни одно не должно уйти в модель.
        forbidden=["customer-91823", "ivan@example.com", str(test_id), str(company_id)],
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["run_query", "run_query"]
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    tool_results = [message.text for message in messages if message.role == MessageRole.TOOL]
    assert tool_results, "результатов инструмента нет — сценарий не доигран"
    # Наружу ушли форма ответа и агрегаты — значений строк в ответе нет.
    done = json.loads(tool_results[-1])
    assert set(done) == {"status", "run_id", "shape", "aggregates", "truncated"}
    assert set(done["shape"]) == {"columns", "rows", "truncated"}
    assert all(set(column) == {"name", "type"} for column in done["shape"]["columns"])


async def test_a_similar_past_test_tempers_the_expected_effect(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Any,
    make_company: MakeCompany,
) -> None:
    """H2–H4: прошлый тест — подсказка о реалистичном эффекте, не значение плана."""
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="uses_a_similar_past_test",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Ожидаю рост на 10%"],
        toolbox=None,
        settings=settings,
    )

    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["find_similar_tests"]
    # Подсказка осталась разговором: в план ассистент её не записал.
    version = await tests.latest_plan_version(db, company_id=company_id, test_id=test_id)
    assert version is None


async def test_the_step_limit_stops_a_loop_and_says_so(
    db: AsyncSession, sessions: async_sessionmaker[AsyncSession], make_company: MakeCompany
) -> None:
    """Модель ходит по кругу — цикл рвётся по лимиту, а человек об этом читает."""
    company_id, test_id, author_id = await make_design_test(db, make_company)

    [result] = await replay(
        db,
        sessions,
        scenario="stops_at_the_step_limit",
        company_id=company_id,
        test_id=test_id,
        author_id=author_id,
        says=["Разберись сам"],
        toolbox=schema_tool(),
        settings=settings_for(max_steps=4),
    )

    assert result.outcome is loop.Outcome.STEP_LIMIT
    assert result.steps == 4
    messages = await tests.list_messages(db, company_id=company_id, test_id=test_id)
    assert messages[-1].context["kind"] == "stopped"
