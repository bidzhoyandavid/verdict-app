"""Модель тестов: статусы, версии плана, обязательные вопросы, изоляция (T1–T9, H1)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany
from verdict.core.errors import ConflictError, ForbiddenError, NotFoundError
from verdict.modules.audit.models import AuditLog
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft
from verdict.modules.org import service as org
from verdict.modules.org.models import Locale, Role, User
from verdict.modules.org.permissions import MATRIX, Permission
from verdict.modules.tests import repo, transitions
from verdict.modules.tests import service as tests

# Модели и схемы называются Test*: под своими именами pytest принимает их за
# тестовые классы и ругается на сборку, поэтому берём их через псевдонимы.
from verdict.modules.tests.models import BoardColumn, MessageRole, Platform
from verdict.modules.tests.models import TestPlanVersion as PlanVersion
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.tests.service import PlanDraft
from verdict.modules.tests.service import TestDraft as NewTest

pytestmark = pytest.mark.stage_4


async def make_metric(db: AsyncSession, company_id: uuid.UUID, actor_id: uuid.UUID) -> uuid.UUID:
    metric = await catalog.create_metric(
        db,
        company_id=company_id,
        actor_id=actor_id,
        draft=MetricDraft(
            name=f"Конверсия {uuid.uuid4().hex[-6:]}",
            unit=MetricUnit.USER,
            metric_type=MetricType.PROPORTION,
            direction=MetricDirection.UP,
            definition="Доля пользователей с заказом",
        ),
    )
    await db.commit()
    return metric.id


async def make_product(db: AsyncSession, company_id: uuid.UUID, actor_id: uuid.UUID) -> User:
    """Продакт той же компании: он автор чужих тестов и предлагатель метрик."""
    invited = await org.invite_members(
        db,
        company_id=company_id,
        emails=[f"product-{uuid.uuid4().hex[-8:]}@example.com"],
        role=Role.PRODUCT,
        team_ids=[],
        locale=Locale.RU,
        actor_id=actor_id,
    )
    await db.commit()
    return invited[0]


async def make_team(db: AsyncSession, company_id: uuid.UUID, actor_id: uuid.UUID) -> uuid.UUID:
    team = await org.create_team(
        db,
        company_id=company_id,
        name=f"Рост {uuid.uuid4().hex[-6:]}",
        description="Рост выручки",
        approver_ids=[],
        actor_id=actor_id,
    )
    await db.commit()
    return team.id


async def full_draft(db: AsyncSession, company_id: uuid.UUID, owner_id: uuid.UUID) -> NewTest:
    return NewTest(
        name=f"Новая кнопка оплаты {uuid.uuid4().hex[-6:]}",
        team_id=await make_team(db, company_id, owner_id),
        change="Кнопка оплаты становится зелёной",
        hypothesis="Зелёная кнопка заметнее, заказов станет больше",
        audience="Все пользователи приложения",
        platform=Platform.IOS,
        planned_start=date(2027, 1, 15),
        primary_metric_id=await make_metric(db, company_id, owner_id),
    )


async def test_backlog_needs_only_a_name(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()
    team_id = await make_team(db, created.company.id, created.owner.id)

    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=NewTest(name="Идея про онбординг", team_id=team_id),
    )
    await db.commit()

    assert test.status == Status.BACKLOG
    assert tests.column_of(test) is BoardColumn.BACKLOG
    assert test.primary_metric_id is None


async def test_design_starts_without_the_form(db: AsyncSession, make_company: MakeCompany) -> None:
    """Форму собирает разговор с ассистентом; полной она нужна к отправке на проверку."""
    created = await make_company()
    team_id = await make_team(db, created.company.id, created.owner.id)

    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=NewTest(name="Без гипотезы", team_id=team_id),
        status=Status.DESIGN,
    )

    assert test.status == Status.DESIGN
    assert tests.missing_form(test) == ["change", "hypothesis", "primary_metric_id"]


async def test_start_design_moves_from_backlog(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=draft
    )
    await db.commit()

    moved = await tests.start_design(
        db, company_id=created.company.id, actor_id=created.owner.id, test_id=test.id
    )
    await db.commit()

    assert moved.status == Status.DESIGN
    assert tests.column_of(moved) is BoardColumn.DESIGN
    entry = await db.scalar(
        select(AuditLog).where(AuditLog.action == "test.status", AuditLog.object_id == test.id)
    )
    assert entry is not None
    assert entry.details["from"] == "backlog"
    assert entry.details["to"] == "design"


async def test_an_idea_without_a_metric_becomes_a_test(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    team_id = await make_team(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=NewTest(name="Идея без метрики", team_id=team_id, change="что-то", hypothesis="x"),
    )
    await db.commit()

    moved = await tests.start_design(
        db, company_id=created.company.id, actor_id=created.owner.id, test_id=test.id
    )

    assert moved.status == Status.DESIGN
    assert tests.missing_form(moved) == ["primary_metric_id"]


async def test_only_author_works_on_the_design(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()
    stranger = await make_product(db, created.company.id, created.owner.id)
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=draft
    )
    await db.commit()

    with pytest.raises(ForbiddenError) as failure:
        await tests.start_design(
            db, company_id=created.company.id, actor_id=stranger.id, test_id=test.id
        )

    assert failure.value.code == "test_not_author"


async def test_proposed_metric_cannot_be_primary(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    product = await make_product(db, created.company.id, created.owner.id)
    proposed = await catalog.create_metric(
        db,
        company_id=created.company.id,
        actor_id=product.id,
        draft=MetricDraft(
            name="Предложенная метрика",
            unit=MetricUnit.USER,
            metric_type=MetricType.MEAN,
            direction=MetricDirection.UP,
        ),
        proposed=True,
    )
    team_id = await make_team(db, created.company.id, created.owner.id)
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await tests.create_test(
            db,
            company_id=created.company.id,
            actor_id=created.owner.id,
            draft=NewTest(
                name="Тест на предложенной метрике",
                team_id=team_id,
                change="что меняем",
                hypothesis="гипотеза",
                primary_metric_id=proposed.id,
            ),
        )

    assert failure.value.code == "metric_not_usable"


async def test_plan_versions_are_numbered_and_append_only(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    await db.commit()

    first = await tests.add_plan_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        test_id=test.id,
        draft=PlanDraft(plan={"randomization_unit": "user"}, answers={"variants": 2}),
    )
    second = await tests.update_plan_fields(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        test_id=test.id,
        fields={"variants": 3},
    )
    await db.commit()

    assert (first.number, second.number) == (1, 2)
    # Правка поля не трогает прежнюю версию и не теряет прежние поля.
    assert first.plan == {"randomization_unit": "user"}
    assert second.plan == {"randomization_unit": "user", "variants": 3}
    assert second.answers == {"variants": 2}

    versions = await tests.list_plan_versions(db, company_id=created.company.id, test_id=test.id)
    assert [version.number for version in versions] == [2, 1]


async def test_frozen_plan_version_is_read_only_in_the_database(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    version = await tests.add_plan_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        test_id=test.id,
        draft=PlanDraft(plan={"variants": 2}),
    )
    await tests.freeze_plan_version(
        db, company_id=created.company.id, actor_id=created.owner.id, version_id=version.id
    )
    await db.commit()

    with pytest.raises(DBAPIError) as failure:
        await db.execute(
            text("UPDATE test_plan_version SET plan = '{\"variants\": 9}' WHERE id = :id"),
            {"id": version.id},
        )
    assert "frozen test plan version is read-only" in str(failure.value)
    await db.rollback()


async def test_freezing_twice_is_refused(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    version = await tests.add_plan_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        test_id=test.id,
        draft=PlanDraft(),
    )
    await tests.freeze_plan_version(
        db, company_id=created.company.id, actor_id=created.owner.id, version_id=version.id
    )
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await tests.freeze_plan_version(
            db, company_id=created.company.id, actor_id=created.owner.id, version_id=version.id
        )

    assert failure.value.code == "plan_frozen"


async def test_missing_answers_lists_what_the_assistant_still_needs(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    version = await tests.add_plan_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        test_id=test.id,
        draft=PlanDraft(answers={"expected_effect": "2 %", "randomization_unit": "user"}),
    )
    await db.commit()

    assert tests.missing_answers(version) == ["guardrails", "exclusions", "variants"]
    assert tests.missing_answers(None) == list(tests.REQUIRED_ANSWERS)

    answered = await tests.update_plan_fields(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        test_id=test.id,
        fields={},
        answers={"guardrails": "отписки", "exclusions": "сотрудники", "variants": 2},
    )
    await db.commit()
    assert tests.missing_answers(answered) == []


async def test_plan_version_needs_the_test_in_design(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=draft
    )
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await tests.add_plan_version(
            db,
            company_id=created.company.id,
            actor_id=created.owner.id,
            test_id=test.id,
            draft=PlanDraft(),
        )

    assert failure.value.code == "test_not_in_design"


@pytest.mark.parametrize(
    ("source", "target", "allowed"),
    [
        (Status.BACKLOG, Status.DESIGN, True),
        (Status.BACKLOG, Status.DESIGN_REVIEW, False),
        (Status.DESIGN, Status.DESIGN_REVIEW, True),
        (Status.DESIGN, Status.APPROVED, False),
        (Status.DESIGN_REVIEW, Status.DESIGN_RETURNED, True),
        (Status.DESIGN_RETURNED, Status.DESIGN_REVIEW, True),
        (Status.DECIDED, Status.DESIGN, False),
    ],
)
def test_transition_map_follows_the_lifecycle(
    source: Status, target: Status, allowed: bool
) -> None:
    assert transitions.can_move(source, target) is allowed


def test_every_status_has_a_board_column() -> None:
    from verdict.modules.tests.models import COLUMN_OF

    assert set(COLUMN_OF) == set(Status)


async def test_bad_transition_is_refused(db: AsyncSession, make_company: MakeCompany) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=draft
    )
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await transitions.move(db, test=test, target=Status.APPROVED, actor_id=created.owner.id)

    assert failure.value.code == "test_bad_transition"


async def test_waiting_days_counts_from_the_status_change(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=draft
    )
    await db.commit()

    test.status_changed_at = datetime.now(UTC) - timedelta(days=3)
    assert tests.waiting_days(test) == 3


async def test_messages_keep_the_author_only_for_people(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    draft = await full_draft(db, created.company.id, created.owner.id)
    test = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    await tests.add_message(
        db,
        company_id=created.company.id,
        test_id=test.id,
        role=MessageRole.USER,
        text="Хочу проверить новую кнопку оплаты",
        author_id=created.owner.id,
    )
    await tests.add_message(
        db,
        company_id=created.company.id,
        test_id=test.id,
        role=MessageRole.ASSISTANT,
        text="Какая единица рандомизации?",
        author_id=created.owner.id,
    )
    await db.commit()

    messages = await tests.list_messages(db, company_id=created.company.id, test_id=test.id)
    assert [message.role for message in messages] == [MessageRole.USER, MessageRole.ASSISTANT]
    assert messages[0].author_id == created.owner.id
    # У ответа модели автора нет, даже если его передали: это сообщение не человека.
    assert messages[1].author_id is None


async def test_name_is_unique_among_living_tests(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    team_id = await make_team(db, created.company.id, created.owner.id)
    first = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=NewTest(name="Одно название", team_id=team_id),
    )
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await tests.create_test(
            db,
            company_id=created.company.id,
            actor_id=created.owner.id,
            draft=NewTest(name="одно НАЗВАНИЕ", team_id=team_id),
        )
    assert failure.value.code == "test_name_taken"

    # После удаления название снова свободно: частичный индекс считает живые.
    await tests.archive_test(
        db, company_id=created.company.id, actor_id=created.owner.id, test_id=first.id
    )
    await db.commit()
    again = await tests.create_test(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=NewTest(name="Одно название", team_id=team_id),
    )
    await db.commit()
    assert again.id != first.id


async def test_company_isolation_holds_for_tests(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    mine = await make_company()
    theirs = await make_company()
    draft = await full_draft(db, mine.company.id, mine.owner.id)
    test = await tests.create_test(
        db, company_id=mine.company.id, actor_id=mine.owner.id, draft=draft
    )
    await db.commit()

    assert await repo.get_test(db, company_id=theirs.company.id, test_id=test.id) is None
    with pytest.raises(NotFoundError):
        await tests.get_test(db, company_id=theirs.company.id, test_id=test.id)
    assert await tests.list_tests(db, company_id=theirs.company.id) == []


async def test_plan_version_of_another_company_is_impossible(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    mine = await make_company()
    theirs = await make_company()
    draft = await full_draft(db, mine.company.id, mine.owner.id)
    test = await tests.create_test(
        db,
        company_id=mine.company.id,
        actor_id=mine.owner.id,
        draft=draft,
        status=Status.DESIGN,
    )
    await db.commit()

    db.add(
        PlanVersion(
            test_id=test.id,
            company_id=theirs.company.id,
            number=1,
            plan={},
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


def test_matrix_covers_the_test_rows_of_section_16() -> None:
    # «Создавать тесты, вести дизайн» — все три роли; «Смотреть тесты» — тоже,
    # разница в том, чьи команды видно, и это решает сервис, а не матрица.
    assert MATRIX[Permission.MANAGE_TESTS] == frozenset(Role)
    assert MATRIX[Permission.VIEW_TESTS] == frozenset(Role)
