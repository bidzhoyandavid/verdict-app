"""Доступ к таблицам тестов. Любой запрос — с фильтром по company_id."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.tests.models import (
    Approval,
    ApprovalDecision,
    ApprovalKind,
    DecisionKind,
    DevTask,
    Message,
    PlanChange,
    PlanChangeStatus,
    Test,
    TestDecision,
    TestPlanVersion,
    TestStatus,
)


async def get_test(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> Test | None:
    stmt = select(Test).where(
        Test.id == test_id, Test.company_id == company_id, Test.deleted_at.is_(None)
    )
    return await session.scalar(stmt)


async def lock_test(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> Test | None:
    """Строка теста под блокировкой до конца транзакции.

    `populate_existing` обязателен: без него сессия вернёт ранее прочитанный
    объект, и проверка статуса пойдёт по устаревшим данным.
    """
    stmt = (
        select(Test)
        .where(Test.id == test_id, Test.company_id == company_id, Test.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)


async def open_reviews(
    session: AsyncSession, *, company_id: uuid.UUID, user_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Сколько проверок сейчас за каждым: взятых и отправленных лично ему."""
    stmt = (
        select(Test.reviewer_id, func.count())
        .where(
            Test.company_id == company_id,
            Test.reviewer_id.in_(user_ids),
            Test.status.in_((TestStatus.DESIGN_REVIEW, TestStatus.CONCLUSION_REVIEW)),
            Test.deleted_at.is_(None),
        )
        .group_by(Test.reviewer_id)
    )
    rows = (await session.execute(stmt)).all()
    return {user_id: count for user_id, count in rows if user_id is not None}


async def lock_untaken_reviews(session: AsyncSession, *, sent_before: datetime) -> list[Test]:
    """Отправленные, но никем не взятые тесты всех компаний — для напоминания.

    Занятые строки пропускаем: их как раз берут в работу или отзывают, а
    следующий проход через час увидит итог.
    """
    stmt = (
        select(Test)
        .where(
            Test.status == TestStatus.DESIGN_REVIEW,
            Test.review_taken_at.is_(None),
            Test.review_reminded_at.is_(None),
            Test.status_changed_at <= sent_before,
            Test.deleted_at.is_(None),
        )
        .order_by(Test.status_changed_at)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return list(await session.scalars(stmt))


async def lock_finishing(session: AsyncSession, *, stop_by: date) -> list[Test]:
    """Идущие тесты всех компаний, у которых дата остановки не позже `stop_by`."""
    stmt = (
        select(Test)
        .where(
            Test.status == TestStatus.RUNNING,
            Test.planned_stop <= stop_by,
            Test.deleted_at.is_(None),
        )
        .order_by(Test.planned_stop)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return list(await session.scalars(stmt))


async def pending_change(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> PlanChange | None:
    stmt = select(PlanChange).where(
        PlanChange.test_id == test_id,
        PlanChange.company_id == company_id,
        PlanChange.status == PlanChangeStatus.PENDING,
    )
    return await session.scalar(stmt)


async def list_changes(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[PlanChange]:
    """Просьбы изменить план, сверху последняя (H1)."""
    stmt = (
        select(PlanChange)
        .where(PlanChange.test_id == test_id, PlanChange.company_id == company_id)
        .order_by(PlanChange.created_at.desc(), PlanChange.id.desc())
    )
    return list((await session.scalars(stmt)).all())


async def tests_with_pending_change(
    session: AsyncSession, *, company_id: uuid.UUID, test_ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    stmt = select(PlanChange.test_id).where(
        PlanChange.company_id == company_id,
        PlanChange.test_id.in_(test_ids),
        PlanChange.status == PlanChangeStatus.PENDING,
    )
    return set(await session.scalars(stmt))


async def get_dev_task(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> DevTask | None:
    stmt = select(DevTask).where(DevTask.test_id == test_id, DevTask.company_id == company_id)
    return await session.scalar(stmt.execution_options(populate_existing=True))


async def list_approvals(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[Approval]:
    stmt = (
        select(Approval)
        .where(Approval.test_id == test_id, Approval.company_id == company_id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
    )
    return list((await session.scalars(stmt)).all())


async def last_return(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> Approval | None:
    """Последний возврат дизайна: к этому аналитику тест и вернётся (15.4)."""
    stmt = (
        select(Approval)
        .where(
            Approval.test_id == test_id,
            Approval.company_id == company_id,
            Approval.kind == ApprovalKind.DESIGN,
            Approval.decision == ApprovalDecision.RETURNED,
        )
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
    )
    return await session.scalar(stmt)


async def list_tests(
    session: AsyncSession,
    company_id: uuid.UUID,
    *,
    team_ids: list[uuid.UUID] | None = None,
    statuses: list[TestStatus] | None = None,
) -> list[Test]:
    """Тесты для канбана (S6).

    `team_ids` — ограничение видимости: аналитик и продакт видят свои команды,
    владелец — все (раздел 16). Пустой список означает «ни одной команды», а не
    «все», поэтому проверяется на None отдельно.
    """
    stmt = select(Test).where(Test.company_id == company_id, Test.deleted_at.is_(None))
    if team_ids is not None:
        stmt = stmt.where(Test.team_id.in_(team_ids))
    if statuses is not None:
        stmt = stmt.where(Test.status.in_(statuses))
    return list((await session.scalars(stmt.order_by(Test.status_changed_at.desc()))).all())


# Имя без префикса test_ намеренно: иначе pytest и ruff считают функцию тестом.
async def last_number(session: AsyncSession, *, company_id: uuid.UUID, prefix: str) -> int:
    """Последний выданный номер. Удалённые тесты считаются: их номер не переиспользуют."""
    stmt = select(func.max(Test.number)).where(
        Test.company_id == company_id, Test.code_prefix == prefix
    )
    return await session.scalar(stmt) or 0


async def name_taken(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    name: str,
    exclude: uuid.UUID | None = None,
) -> bool:
    """Название в компании уникально: два «Новая кнопка оплаты» не различить."""
    stmt = select(Test.id).where(
        Test.company_id == company_id,
        func.lower(Test.name) == name.lower(),
        Test.deleted_at.is_(None),
    )
    if exclude is not None:
        stmt = stmt.where(Test.id != exclude)
    return (await session.scalar(stmt)) is not None


async def count_by_status(session: AsyncSession, company_id: uuid.UUID) -> dict[str, int]:
    """Сколько тестов в каждом статусе: числа в заголовках колонок S6."""
    stmt = (
        select(Test.status, func.count())
        .where(Test.company_id == company_id, Test.deleted_at.is_(None))
        .group_by(Test.status)
    )
    return {status: count for status, count in (await session.execute(stmt)).all()}


async def list_plan_versions(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[TestPlanVersion]:
    """Версии плана от новой к старой: на экране сверху последняя (S8)."""
    stmt = (
        select(TestPlanVersion)
        .where(TestPlanVersion.test_id == test_id, TestPlanVersion.company_id == company_id)
        .order_by(TestPlanVersion.number.desc())
    )
    return list((await session.scalars(stmt)).all())


async def latest_plan_version(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> TestPlanVersion | None:
    stmt = (
        select(TestPlanVersion)
        .where(TestPlanVersion.test_id == test_id, TestPlanVersion.company_id == company_id)
        .order_by(TestPlanVersion.number.desc())
        .limit(1)
    )
    return await session.scalar(stmt)


async def get_plan_version(
    session: AsyncSession, *, company_id: uuid.UUID, version_id: uuid.UUID
) -> TestPlanVersion | None:
    stmt = select(TestPlanVersion).where(
        TestPlanVersion.id == version_id, TestPlanVersion.company_id == company_id
    )
    return await session.scalar(stmt)


async def next_plan_number(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> int:
    stmt = select(func.coalesce(func.max(TestPlanVersion.number), 0)).where(
        TestPlanVersion.test_id == test_id, TestPlanVersion.company_id == company_id
    )
    return int(await session.scalar(stmt) or 0) + 1


async def list_messages(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, limit: int | None = None
) -> list[Message]:
    """Переписка по возрастанию времени: так её читает и человек, и цикл агента."""
    stmt = (
        select(Message)
        .where(Message.test_id == test_id, Message.company_id == company_id)
        .order_by(Message.created_at, Message.id)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list((await session.scalars(stmt)).all())


async def running_tests(
    session: AsyncSession, company_id: uuid.UUID, *, exclude: uuid.UUID | None = None
) -> list[Test]:
    """Идущие тесты компании: по ним считаются пересечения (T8, шаг 2)."""
    stmt = select(Test).where(
        Test.company_id == company_id,
        Test.deleted_at.is_(None),
        Test.status.in_([TestStatus.APPROVED, TestStatus.RUNNING]),
    )
    if exclude is not None:
        stmt = stmt.where(Test.id != exclude)
    return list((await session.scalars(stmt)).all())


async def similar_tests(
    session: AsyncSession,
    company_id: uuid.UUID,
    *,
    metric_id: uuid.UUID | None,
    team_id: uuid.UUID | None,
    exclude: uuid.UUID | None = None,
    limit: int = 10,
) -> list[Test]:
    """Прошлые тесты по той же главной метрике или той же команде (H2–H4).

    Только завершённые: идущий тест ещё ничему не научил, а его ожидания —
    такая же гипотеза, как та, что сейчас пишут.
    """
    conditions = []
    if metric_id is not None:
        conditions.append(Test.primary_metric_id == metric_id)
    if team_id is not None:
        conditions.append(Test.team_id == team_id)
    if not conditions:
        return []

    stmt = select(Test).where(
        Test.company_id == company_id,
        Test.deleted_at.is_(None),
        Test.status.in_([TestStatus.CONCLUDED, TestStatus.DECIDED]),
        or_(*conditions),
    )
    if exclude is not None:
        stmt = stmt.where(Test.id != exclude)
    return list(
        (await session.scalars(stmt.order_by(Test.status_changed_at.desc()).limit(limit))).all()
    )


async def get_message(
    session: AsyncSession, *, company_id: uuid.UUID, message_id: uuid.UUID
) -> Message | None:
    stmt = select(Message).where(Message.id == message_id, Message.company_id == company_id)
    return await session.scalar(stmt)


async def list_messages_after(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, after: uuid.UUID | None
) -> list[Message]:
    """Сообщения после указанного — для потока SSE (S8).

    Отбор по порядку (`created_at`, `id`), а не по времени: у двух сообщений
    одного шага время совпадает до микросекунд, и по времени их не различить.
    """
    stmt = select(Message).where(Message.test_id == test_id, Message.company_id == company_id)
    if after is not None:
        anchor = select(Message.created_at, Message.id).where(
            Message.id == after, Message.company_id == company_id
        )
        row = (await session.execute(anchor)).first()
        if row is not None:
            created_at, anchor_id = row
            stmt = stmt.where(
                tuple_(Message.created_at, Message.id) > tuple_(created_at, anchor_id)
            )
    return list((await session.scalars(stmt.order_by(Message.created_at, Message.id))).all())


def _like(text: str) -> str:
    # Экранируем служебные символы LIKE: иначе «%» в словах продакта ищет всё.
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def decided_tests(
    session: AsyncSession,
    company_id: uuid.UUID,
    *,
    team_ids: Sequence[uuid.UUID] | None,
    search: str | None = None,
    metric_id: uuid.UUID | None = None,
    kind: DecisionKind | None = None,
    since: datetime | None = None,
    before: datetime | None = None,
) -> list[tuple[Test, TestDecision]]:
    """Завершённые тесты с окончательным решением (S16-h), сверху свежие.

    Окончательное — «выкатить» или «не выкатывать»: «продлить» тест не завершает,
    и у решённого теста такое решение одно. Удалённые не показываются, но
    хранятся (раздел 14).
    """
    stmt = (
        select(Test, TestDecision)
        .join(
            TestDecision,
            (TestDecision.test_id == Test.id) & (TestDecision.company_id == Test.company_id),
        )
        .where(
            Test.company_id == company_id,
            Test.deleted_at.is_(None),
            Test.status == TestStatus.DECIDED,
            TestDecision.kind.in_([DecisionKind.SHIP, DecisionKind.NO_SHIP]),
        )
        .order_by(TestDecision.created_at.desc(), Test.id.desc())
    )
    if team_ids is not None:
        stmt = stmt.where(Test.team_id.in_(team_ids))
    if search and search.strip():
        pattern = _like(search.strip())
        stmt = stmt.where(
            or_(Test.name.ilike(pattern, escape="\\"), Test.hypothesis.ilike(pattern, escape="\\"))
        )
    if metric_id is not None:
        stmt = stmt.where(Test.primary_metric_id == metric_id)
    if kind is not None:
        stmt = stmt.where(TestDecision.kind == kind)
    if since is not None:
        stmt = stmt.where(TestDecision.created_at >= since)
    if before is not None:
        stmt = stmt.where(TestDecision.created_at < before)
    rows = await session.execute(stmt)
    return [(test, decision) for test, decision in rows.all()]
