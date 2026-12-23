"""Публичный интерфейс модуля tests: тесты, версии плана, переписка.

Другие модули ходят сюда, а не в таблицы тестов (правило модульного монолита).
Права проверяет вызывающий по матрице раздела 16 — кроме одного: «автор»
проверяется здесь, потому что это свойство самого теста, а не роли.
Статус меняется только через `transitions.move`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from psycopg.errors import LockNotAvailable
from sqlalchemy import text as sql_text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, ForbiddenError, NotFoundError, register_messages
from verdict.core.workdays import add_working_days
from verdict.modules.analysis import comparisons, power
from verdict.modules.audit import service as audit
from verdict.modules.catalog import service as catalog
from verdict.modules.org import service as org
from verdict.modules.tests import overlaps, plan_diff, repo, schemas, transitions
from verdict.modules.tests.models import (
    COLUMN_OF,
    BoardColumn,
    DecisionKind,
    Message,
    MessageRole,
    Platform,
    Test,
    TestDecision,
    TestPlanVersion,
    TestStatus,
    Turn,
)

register_messages(
    {
        "test_name_taken": {
            "ru": "Тест с таким названием уже есть. Выберите другое название.",
            "en": "A test with this name already exists. Choose another name.",
        },
        "test_not_author": {
            "ru": "Вести дизайн теста может только его автор. Попросите автора внести правку.",
            "en": "Only the test's author can work on its design. Ask the author to make the "
            "change.",
        },
        "test_form_incomplete": {
            "ru": "Не хватает основного: что меняем, гипотеза, главная метрика. Расскажите "
            "ассистенту или откройте форму теста и заполните поля.",
            "en": "The basics are missing: the change, the hypothesis, the primary metric. Tell "
            "the assistant or fill in the test form.",
        },
        "idea_rejected": {
            "ru": "Идея отклонена. Верните её в бэклог, чтобы продолжить работу над ней.",
            "en": "The idea is rejected. Return it to the backlog to keep working on it.",
        },
        "idea_not_in_backlog": {
            "ru": "Отклонить можно только идею из бэклога. Сначала верните тест в бэклог.",
            "en": "Only a backlog idea can be rejected. Return the test to the backlog first.",
        },
        "idea_reason_required": {
            "ru": "Напишите, почему идею не берём: причина останется в бэклоге.",
            "en": "Write why the idea is not taken: the reason stays in the backlog.",
        },
        "metric_not_usable": {
            "ru": "Эту метрику нельзя выбрать главной: она в архиве или ещё предложена. "
            "Выберите другую или попросите аналитика принять её в каталоге.",
            "en": "This metric cannot be the primary one: it is archived or still proposed. "
            "Choose another one or ask an analyst to accept it in the catalog.",
        },
        "plan_frozen": {
            "ru": "Эта версия плана заморожена: правка создаёт следующую.",
            "en": "This plan version is frozen: an edit creates the next one.",
        },
        "plan_field_invalid": {
            "ru": "Поле плана не сохранено: значение не подходит. Проверьте, что числа "
            "введены без букв, а доли вариантов в сумме дают 100 %.",
            "en": "The plan field was not saved: the value does not fit. Check that numbers "
            "have no letters and that variant shares add up to 100%.",
        },
        "test_busy": {
            "ru": "План теста сейчас меняется. Повторите через минуту.",
            "en": "The test plan is being changed right now. Try again in a minute.",
        },
        "test_not_in_design": {
            "ru": "План правят, пока тест в дизайне. Если тест на проверке, отзовите его или "
            "дождитесь возврата; после одобрения запросите изменение плана.",
            "en": "The plan is edited while the test is in design. If it is in review, "
            "withdraw it or wait for its return; after approval, request a plan change.",
        },
    }
)

# Обязательные вопросы ассистента (T3): пока на них нет ответов, тест не уходит
# на проверку. Список живёт в коде, а не в промпте, — модель не может его
# сократить, а экран показывает ровно то, чего не хватает.
REQUIRED_ANSWERS: tuple[str, ...] = (
    "expected_effect",
    "randomization_unit",
    "guardrails",
    "exclusions",
    "variants",
)

# Статусы, в которых автор правит дизайн (раздел 5).
DESIGN_STATUSES = frozenset({TestStatus.DESIGN, TestStatus.DESIGN_RETURNED})


@dataclass(frozen=True, slots=True)
class TestDraft:
    """Короткая форма S7. Для бэклога обязательно только название и команда."""

    name: str
    team_id: uuid.UUID
    change: str = ""
    hypothesis: str = ""
    audience: str = ""
    platform: Platform = Platform.WEB
    planned_start: date | None = None
    primary_metric_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class PlanDraft:
    """Содержимое версии плана: поля дизайна, предрасчёт и ответы на вопросы."""

    plan: dict[str, Any] = field(default_factory=dict)
    estimate: dict[str, Any] = field(default_factory=dict)
    answers: dict[str, Any] = field(default_factory=dict)
    metric_version_id: uuid.UUID | None = None
    example_version_id: uuid.UUID | None = None
    baseline_run_id: uuid.UUID | None = None


async def get_test(session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID) -> Test:
    test = await repo.get_test(session, company_id=company_id, test_id=test_id)
    if test is None:
        raise NotFoundError("test")
    return test


async def lock_test(session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID) -> Test:
    """Тест под блокировкой: действия, меняющие план или статус, идут по очереди.

    Без неё правка, начатая до отправки, легла бы новой версией уже на проверке.
    Ждём недолго: шаг агента держит свою транзакцию минутами, и запрос человека
    не должен висеть вместе с ним. Точка сохранения — чтобы отказ по ожиданию
    не обрывал транзакцию вызывающего.
    """
    await session.flush()
    try:
        async with session.begin_nested():
            await session.execute(sql_text("SET LOCAL lock_timeout = '3s'"))
            test = await repo.lock_test(session, company_id=company_id, test_id=test_id)
    except OperationalError as error:
        if isinstance(error.orig, LockNotAvailable):
            raise ConflictError("test_busy") from error
        raise
    if test is None:
        raise NotFoundError("test")
    return test


def column_of(test: Test) -> BoardColumn:
    """Колонка канбана теста (S6): считается по статусу, не хранится."""
    return COLUMN_OF[TestStatus(test.status)]


def waiting_days(test: Test, *, now: datetime | None = None) -> int:
    """Сколько тест стоит в текущем статусе: карточка S6 краснеет после двух дней."""
    moment = now or datetime.now(UTC)
    return max((moment - test.status_changed_at).days, 0)


# Карточка краснеет, когда ход за кем-то дольше двух рабочих дней (S6) — тот же
# срок, что у напоминания «проверку никто не взял» (15.4).
OVERDUE_WORKING_DAYS = 2


def overdue(test: Test, *, turn: Turn, zone: ZoneInfo, now: datetime | None = None) -> bool:
    """Ждут дольше срока. Идущий тест и принятое решение никого не ждут — не краснеют."""
    if turn is Turn.NOBODY:
        return False
    moment = now or datetime.now(UTC)
    return add_working_days(test.status_changed_at, OVERDUE_WORKING_DAYS, zone=zone) <= moment


def require_author(test: Test, actor_id: uuid.UUID | None) -> None:
    """«Отправлять на проверку — автор» (раздел 16); дизайн ведёт тоже автор."""
    if actor_id is None or test.author_id != actor_id:
        raise ForbiddenError("test_not_author")


def missing_answers(version: TestPlanVersion | None) -> list[str]:
    """Чего не хватает, чтобы уйти на проверку (T3). Пусто — можно отправлять."""
    answers = version.answers if version is not None else {}
    return [name for name in REQUIRED_ANSWERS if not answers.get(name)]


async def create_test(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    draft: TestDraft,
    status: TestStatus = TestStatus.BACKLOG,
) -> Test:
    """Создать тест: идею в бэклог (S6) или сразу дизайн — его начинают с разговора (S7)."""
    if await repo.name_taken(session, company_id=company_id, name=draft.name):
        raise ConflictError("test_name_taken")
    if draft.primary_metric_id is not None:
        await _check_metric(session, company_id=company_id, metric_id=draft.primary_metric_id)

    test = Test(
        company_id=company_id,
        team_id=draft.team_id,
        name=draft.name,
        status=status,
        change=draft.change,
        hypothesis=draft.hypothesis,
        audience=draft.audience,
        platform=draft.platform,
        planned_start=draft.planned_start,
        primary_metric_id=draft.primary_metric_id,
        author_id=actor_id,
        status_changed_at=datetime.now(UTC),
    )
    if status is not TestStatus.BACKLOG:
        await _assign_code(session, test=test)
    session.add(test)
    await session.flush()
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.create",
        object_type="test",
        object_id=test.id,
        details={"status": status.value, "team_id": str(draft.team_id)},
    )
    return test


async def _assign_code(session: AsyncSession, *, test: Test) -> None:
    """Номер внутри команды. Выдаётся один раз: вернули в бэклог и снова взяли — тот же."""
    if test.number is not None:
        return
    team = await org.lock_team(session, company_id=test.company_id, team_id=test.team_id)
    last = await repo.last_number(session, company_id=test.company_id, prefix=team.key)
    test.code_prefix, test.number = team.key, last + 1


# Сколько первых символов рассказа идёт в название, пока ассистент не дал своё.
WORKING_NAME = 60


async def start_from_story(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    team_id: uuid.UUID,
    story: str,
) -> Test:
    """«Новый тест» с разговора: рассказ продакта — первая реплика чата дизайна."""
    return await create_test(
        session,
        company_id=company_id,
        actor_id=actor_id,
        draft=TestDraft(
            name=await _working_name(session, company_id=company_id, story=story),
            team_id=team_id,
        ),
        status=TestStatus.DESIGN,
    )


async def _working_name(session: AsyncSession, *, company_id: uuid.UUID, story: str) -> str:
    text = " ".join(story.split())
    if len(text) > WORKING_NAME:
        text = text[:WORKING_NAME].rsplit(" ", 1)[0].rstrip(".,;:—- ") + "…"
    name, attempt = text, 1
    while await repo.name_taken(session, company_id=company_id, name=name):
        attempt += 1
        name = f"{text} ({attempt})"
    return name


async def patch_form(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
    fields: dict[str, Any],
) -> Test:
    """Правка части формы: так её заполняет ассистент по ходу разговора."""
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    current = schemas.TestIn.model_validate(test, from_attributes=True).model_dump()
    draft = schemas.validate_form({**current, **fields, "team_id": test.team_id})
    return await update_form(
        session,
        company_id=company_id,
        actor_id=actor_id,
        test_id=test_id,
        draft=TestDraft(**draft.model_dump()),
    )


async def update_form(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
    draft: TestDraft,
) -> Test:
    """Правка короткой формы: до отправки на проверку её меняет автор."""
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    require_author(test, actor_id)
    if TestStatus(test.status) not in DESIGN_STATUSES | {TestStatus.BACKLOG}:
        raise ConflictError("test_not_in_design")
    require_not_rejected(test)
    if await repo.name_taken(session, company_id=company_id, name=draft.name, exclude=test.id):
        raise ConflictError("test_name_taken")
    if draft.primary_metric_id is not None:
        await _check_metric(session, company_id=company_id, metric_id=draft.primary_metric_id)

    if draft.primary_metric_id != test.primary_metric_id:
        await _drop_old_metric_numbers(session, test=test, actor_id=actor_id)

    test.name = draft.name
    test.team_id = draft.team_id
    test.change = draft.change
    test.hypothesis = draft.hypothesis
    test.audience = draft.audience
    test.platform = draft.platform
    test.planned_start = draft.planned_start
    test.primary_metric_id = draft.primary_metric_id
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.update",
        object_type="test",
        object_id=test.id,
        details={},
    )
    return test


async def start_design(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
) -> Test:
    """«Сделать тестом»: бэклог → дизайн.

    Форма здесь не нужна (решение основателя 2026-12-23): гипотезу и метрику
    продакт выясняет с ассистентом. Полной она обязана быть к отправке на проверку.
    """
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    require_author(test, actor_id)
    require_not_rejected(test)
    await _assign_code(session, test=test)
    return await transitions.move(session, test=test, target=TestStatus.DESIGN, actor_id=actor_id)


async def back_to_backlog(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
) -> Test:
    """«Вернуть в бэклог» (S8): версии плана остаются, тест ждёт лучшего времени."""
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    require_author(test, actor_id)
    return await transitions.move(session, test=test, target=TestStatus.BACKLOG, actor_id=actor_id)


def require_not_rejected(test: Test) -> None:
    if test.rejected_at is not None:
        raise ConflictError("idea_rejected")


async def reject_idea(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    reason: str,
) -> Test:
    """Идея не стоит теста: причина остаётся в бэклоге."""
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    require_author(test, actor_id)
    if TestStatus(test.status) is not TestStatus.BACKLOG:
        raise ConflictError("idea_not_in_backlog")
    require_not_rejected(test)
    if not reason.strip():
        raise ConflictError("idea_reason_required")
    test.rejected_at = datetime.now(UTC)
    test.rejected_reason = reason.strip()
    _record_idea(session, test=test, actor_id=actor_id, action="test.idea.rejected")
    return test


async def restore_idea(
    session: AsyncSession, *, company_id: uuid.UUID, actor_id: uuid.UUID, test_id: uuid.UUID
) -> Test:
    """Передумали: идея снова в работе. Повтор ничего не меняет."""
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    require_author(test, actor_id)
    if test.rejected_at is not None:
        test.rejected_at = None
        test.rejected_reason = ""
        _record_idea(session, test=test, actor_id=actor_id, action="test.idea.restored")
    return test


def _record_idea(session: AsyncSession, *, test: Test, actor_id: uuid.UUID, action: str) -> None:
    audit.record(
        session,
        company_id=test.company_id,
        actor_id=actor_id,
        action=action,
        object_type="test",
        object_id=test.id,
        details={},
    )


async def archive_test(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
) -> Test:
    """Мягкое удаление (раздел 14): история и журнал целы."""
    test = await get_test(session, company_id=company_id, test_id=test_id)
    test.deleted_at = datetime.now(UTC)
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.delete",
        object_type="test",
        object_id=test.id,
        details={"status": test.status},
    )
    return test


async def add_plan_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
    draft: PlanDraft,
) -> TestPlanVersion:
    """Новая версия плана (T9, H1): правка поля — следующий номер, не правка строки."""
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    if TestStatus(test.status) not in DESIGN_STATUSES:
        raise ConflictError("test_not_in_design")
    return await append_version(session, test=test, actor_id=actor_id, draft=draft)


async def append_version(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID | None, draft: PlanDraft
) -> TestPlanVersion:
    """Следующий номер плана. Тест уже под блокировкой, право проверил вызывающий."""
    number = await repo.next_plan_number(session, company_id=test.company_id, test_id=test.id)
    version = TestPlanVersion(
        test_id=test.id,
        company_id=test.company_id,
        number=number,
        plan=draft.plan,
        estimate=draft.estimate,
        answers=draft.answers,
        metric_version_id=draft.metric_version_id,
        example_version_id=draft.example_version_id,
        baseline_run_id=draft.baseline_run_id,
        created_by=actor_id,
        analysis=await analysis_plan(session, test=test, plan=draft.plan, answers=draft.answers),
    )
    session.add(version)
    await session.flush()
    audit.record(
        session,
        company_id=test.company_id,
        actor_id=actor_id,
        action="test.plan.version",
        object_type="test_plan_version",
        object_id=version.id,
        details={"test_id": str(test.id), "number": number},
    )
    return version


async def update_plan_fields(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    test_id: uuid.UUID,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
    estimate: dict[str, Any] | None = None,
    baseline_run_id: uuid.UUID | None = None,
) -> TestPlanVersion:
    """Правка полей плана: поверх последней версии создаётся следующая.

    Так работает и экран S8, и инструмент агента `update_plan_field`: одно
    место, где план меняется, — иначе «версия» перестаёт что-либо значить.
    """
    # До чтения последней версии: иначе две правки разом взяли бы одну основу,
    # и вторая молча стёрла бы первую.
    test = await lock_test(session, company_id=company_id, test_id=test_id)
    if TestStatus(test.status) not in DESIGN_STATUSES:
        raise ConflictError("test_not_in_design")
    return await append_edit(
        session,
        test=test,
        actor_id=actor_id,
        fields=fields,
        answers=answers,
        estimate=estimate,
        baseline_run_id=baseline_run_id,
    )


async def append_edit(
    session: AsyncSession,
    *,
    test: Test,
    actor_id: uuid.UUID | None,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
    estimate: dict[str, Any] | None = None,
    baseline_run_id: uuid.UUID | None = None,
) -> TestPlanVersion:
    """Правка поверх последней версии — автора в дизайне или аналитика на проверке.

    Тест уже под блокировкой, право править проверил вызывающий.
    """
    latest = await repo.latest_plan_version(session, company_id=test.company_id, test_id=test.id)
    draft = merge_edit(
        latest,
        fields=fields,
        answers=answers,
        estimate=estimate,
        baseline_run_id=baseline_run_id,
    )
    return await append_version(session, test=test, actor_id=actor_id, draft=draft)


def merge_edit(
    latest: TestPlanVersion | None,
    *,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
    estimate: dict[str, Any] | None = None,
    baseline_run_id: uuid.UUID | None = None,
) -> PlanDraft:
    """Что получится после правки. Отдельно от записи: ассистент правку показывает."""
    old_plan = dict(latest.plan) if latest else {}
    answers = answers or {}
    # Одно имя может лежать и в плане, и в ответах, и главным считается план.
    # Новый ответ обязан вытеснить старое поле, иначе правка ничего не изменит.
    kept = {name: value for name, value in old_plan.items() if name not in answers}
    plan = schemas.validate_plan({**kept, **fields})
    # Базовое значение сменили, а запрос не назвали — значит, ввели руками, и
    # ссылка на прежний запрос стала бы неправдой о том, откуда число.
    same_baseline = plan.get("baseline_value") == old_plan.get("baseline_value")
    if baseline_run_id is None and latest is not None and same_baseline:
        baseline_run_id = latest.baseline_run_id
    return PlanDraft(
        plan=plan,
        # Предрасчёт при правке поля устаревает. Передали новый — берём его, не
        # передали — версия приходит без него, и его считает `recompute`.
        estimate=estimate or {},
        answers={**(latest.answers if latest else {}), **answers},
        metric_version_id=latest.metric_version_id if latest else None,
        example_version_id=latest.example_version_id if latest else None,
        baseline_run_id=baseline_run_id,
    )


async def recompute(session: AsyncSession, *, version: TestPlanVersion) -> None:
    """Предрасчёт новой версии, если в ней есть базовое значение и эффект.

    Нет их — предрасчёта нет: пустые числа честнее выдуманных, а экран в этом
    состоянии показывает «нужно базовое значение» (S8).
    """
    values = plan_diff.merged_fields(version)
    baseline_value = _number(values.get("baseline_value"))
    effect = _number(values.get("expected_effect"))
    if baseline_value is None or effect is None:
        return
    baseline = power.Baseline(
        value=baseline_value,
        std=_number(values.get("baseline_std")),
        units_per_day=_number(values.get("units_per_day")),
    )
    design = power.Design(
        variants=int(_number(values.get("variants")) or 2),
        shares=tuple(float(share) for share in values.get("shares") or ()),
    )
    estimate = await estimate_for_test(
        session,
        company_id=version.company_id,
        test_id=version.test_id,
        baseline=baseline,
        effect=effect,
        design=design,
    )
    version.estimate = estimate.as_dict()
    days = _number(values.get("duration_days"))
    if days and estimate.units_per_day:
        # Срок задан не расчётом: показываем, какой эффект за него поймаем (S10b).
        reached = power.mde_for_days(
            metric_type=estimate.metric_type, baseline=baseline, days=int(days), design=design
        )
        version.estimate = {**version.estimate, "duration_mde_relative": reached.mde_relative}


async def preview_edit(
    session: AsyncSession,
    *,
    test: Test,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
) -> tuple[TestPlanVersion, list[plan_diff.Change]]:
    """Правка без записи: что изменится и какими станут числа (R3).

    Возвращает версию, от которой считали, — применять правку нужно к ней же.
    """
    latest = await repo.latest_plan_version(session, company_id=test.company_id, test_id=test.id)
    if latest is None:
        raise NotFoundError("test_plan_version")
    draft = merge_edit(latest, fields=fields, answers=answers)
    # Объект в сессию не добавляется: это черновик для сравнения, не строка.
    shown = TestPlanVersion(
        test_id=test.id,
        company_id=test.company_id,
        plan=draft.plan,
        estimate=draft.estimate,
        answers=draft.answers,
        metric_version_id=draft.metric_version_id,
        baseline_run_id=draft.baseline_run_id,
        analysis=await analysis_plan(session, test=test, plan=draft.plan, answers=draft.answers),
    )
    await recompute(session, version=shown)
    return latest, plan_diff.compare(latest, shown)


async def plan_changes(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    number: int,
    against: int | None = None,
) -> list[plan_diff.Change]:
    """«Было — стало» версии `number` относительно `against` (по умолчанию предыдущей)."""
    versions = {
        version.number: version
        for version in await repo.list_plan_versions(
            session, company_id=company_id, test_id=test_id
        )
    }
    current = versions.get(number)
    if current is None or (against is not None and against not in versions):
        raise NotFoundError("test_plan_version")
    before = versions.get(number - 1 if against is None else against)
    return plan_diff.compare(before, current) if before is not None else []


# Числа, снятые с прежней главной метрики: для другой они неверны.
METRIC_NUMBERS = frozenset({"baseline_value", "baseline_std", "units_per_day"})


async def _drop_old_metric_numbers(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID | None
) -> None:
    """Сменили главную метрику — предрасчёт и базовые значения уходят вместе с ней.

    Иначе план ушёл бы на проверку с выборкой, посчитанной по другой метрике.
    """
    latest = await repo.latest_plan_version(session, company_id=test.company_id, test_id=test.id)
    if latest is None:
        return
    plan = {name: value for name, value in latest.plan.items() if name not in METRIC_NUMBERS}
    if plan == latest.plan and not latest.estimate and latest.metric_version_id is None:
        return
    await append_version(
        session,
        test=test,
        actor_id=actor_id,
        draft=PlanDraft(plan=plan, answers=dict(latest.answers)),
    )


def as_uuid(value: object) -> uuid.UUID:
    """Ссылка из JSONB плана: там она лежит строкой."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _number(value: object) -> float | None:
    """Число из ответа: их пишет и ассистент, а тип ответа схема не держит."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return float(value)
    except ValueError:
        return None


async def freeze_plan_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    version_id: uuid.UUID,
) -> TestPlanVersion:
    """Заморозка версии: её ставит отправка на проверку (этап 5, правило 15.2)."""
    version = await repo.get_plan_version(session, company_id=company_id, version_id=version_id)
    if version is None:
        raise NotFoundError("test_plan_version")
    if version.frozen_at is not None:
        raise ConflictError("plan_frozen")
    version.frozen_at = datetime.now(UTC)
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.plan.freeze",
        object_type="test_plan_version",
        object_id=version.id,
        details={"test_id": str(version.test_id), "number": version.number},
    )
    return version


async def add_message(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    role: MessageRole,
    text: str,
    context: dict[str, Any] | None = None,
    author_id: uuid.UUID | None = None,
) -> Message:
    """Сообщение переписки (T10). Автор есть только у сообщения человека."""
    message = Message(
        test_id=test_id,
        company_id=company_id,
        role=role,
        text=text,
        context=context or {},
        author_id=author_id if role is MessageRole.USER else None,
    )
    session.add(message)
    await session.flush()
    return message


async def list_messages(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[Message]:
    return await repo.list_messages(session, company_id=company_id, test_id=test_id)


async def get_message(
    session: AsyncSession, *, company_id: uuid.UUID, message_id: uuid.UUID
) -> Message:
    message = await repo.get_message(session, company_id=company_id, message_id=message_id)
    if message is None:
        raise NotFoundError("message")
    return message


async def list_messages_after(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    after: uuid.UUID | None,
) -> list[Message]:
    """Новые сообщения переписки: по ним идёт поток экрана S8."""
    return await repo.list_messages_after(
        session, company_id=company_id, test_id=test_id, after=after
    )


async def list_plan_versions(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[TestPlanVersion]:
    return await repo.list_plan_versions(session, company_id=company_id, test_id=test_id)


async def latest_plan_version(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> TestPlanVersion | None:
    return await repo.latest_plan_version(session, company_id=company_id, test_id=test_id)


async def current_plan(session: AsyncSession, *, test: Test) -> TestPlanVersion | None:
    """План, по которому тест живёт: одобренный, а до одобрения — последний."""
    if test.approved_version_id is not None:
        return await repo.get_plan_version(
            session, company_id=test.company_id, version_id=test.approved_version_id
        )
    return await repo.latest_plan_version(session, company_id=test.company_id, test_id=test.id)


async def list_tests(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    team_ids: Sequence[uuid.UUID] | None = None,
) -> list[Test]:
    return await repo.list_tests(
        session, company_id, team_ids=list(team_ids) if team_ids is not None else None
    )


async def tests_with_pending_change(
    session: AsyncSession, *, company_id: uuid.UUID, tests: Sequence[Test]
) -> set[uuid.UUID]:
    """Тесты, где изменение плана ждёт решения (15.3): отметка на карточке S6."""
    return await repo.tests_with_pending_change(
        session, company_id=company_id, test_ids=[test.id for test in tests]
    )


async def running_tests(
    session: AsyncSession, *, company_id: uuid.UUID, exclude: uuid.UUID | None = None
) -> list[Test]:
    """Для проверки пересечений (T8): кто идёт прямо сейчас."""
    return await repo.running_tests(session, company_id, exclude=exclude)


async def estimate_gaps(session: AsyncSession, *, test: Test) -> list[str]:
    """Чего не хватает предрасчёту. По этому списку ассистент знает, что ещё выяснить."""
    version = await repo.latest_plan_version(session, company_id=test.company_id, test_id=test.id)
    values = plan_diff.merged_fields(version) if version is not None else {}
    needed = ["baseline_value", "expected_effect", "units_per_day"]
    if test.primary_metric_id is None:
        needed.insert(0, "primary_metric_id")
    else:
        metric = await catalog.get_metric(
            session, company_id=test.company_id, metric_id=test.primary_metric_id
        )
        if metric.metric_type != "proportion":
            needed.append("baseline_std")
    return [
        name for name in needed if name == "primary_metric_id" or _number(values.get(name)) is None
    ]


def missing_form(form: Test | TestDraft) -> list[str]:
    """Чего нет в форме теста (S7). Пусто — её хватит для проверки."""
    missing = [name for name in ("change", "hypothesis") if not getattr(form, name)]
    if form.primary_metric_id is None:
        missing.append("primary_metric_id")
    return missing


def require_form(form: Test | TestDraft) -> None:
    """Полная форма S7: без неё тест не уходит на проверку."""
    missing = missing_form(form)
    if missing:
        raise ConflictError("test_form_incomplete", {"missing": missing})


async def estimate_for_test(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    baseline: power.Baseline,
    effect: float,
    effect_kind: power.EffectKind = power.EffectKind.RELATIVE,
    design: power.Design | None = None,
) -> power.Estimate:
    """Предрасчёт для теста (T7): тип метрики берётся из каталога, а не из плана.

    Иначе продакт мог бы выбрать «долю» для метрики-среднего, и формула молча
    посчитала бы не то. Базовые значения приходят из агрегатов запроса (шаг 5)
    или вводятся руками, когда подключения нет (особое состояние S8).
    """
    test = await get_test(session, company_id=company_id, test_id=test_id)
    if test.primary_metric_id is None:
        raise ConflictError("test_form_incomplete")
    metric = await catalog.get_metric(
        session, company_id=company_id, metric_id=test.primary_metric_id
    )
    return power.estimate(
        metric_type=metric.metric_type,
        baseline=baseline,
        effect=effect,
        effect_kind=effect_kind,
        design=design,
    )


async def find_overlaps(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[overlaps.Overlap]:
    """Пересечения с идущими тестами компании (T8). Предупреждение, не запрет."""
    test = await get_test(session, company_id=company_id, test_id=test_id)
    running = await repo.running_tests(session, company_id, exclude=test_id)
    return overlaps.find(test, running)


@dataclass(frozen=True, slots=True)
class SimilarTest:
    """Прошлый тест по той же метрике или команде (H2–H4) — подсказка, не ответ.

    Ожидаемый и полученный эффект отдаются как есть, из замороженной версии
    плана: подставить их в новый план может только человек, нажатием. Иначе
    «реалистичный эффект» становится самоподтверждающимся прогнозом.
    """

    test: Test
    same_metric: bool
    same_team: bool
    expected_effect: Any = None
    plan_number: int | None = None


async def decided_tests(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    team_ids: Sequence[uuid.UUID] | None,
    search: str | None = None,
    metric_id: uuid.UUID | None = None,
    kind: DecisionKind | None = None,
    since: datetime | None = None,
    before: datetime | None = None,
) -> list[tuple[Test, TestDecision]]:
    """История тестов (S16-h, N5): завершённые тесты с окончательным решением."""
    return await repo.decided_tests(
        session,
        company_id,
        team_ids=team_ids,
        search=search,
        metric_id=metric_id,
        kind=kind,
        since=since,
        before=before,
    )


async def similar_tests(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, limit: int = 10
) -> list[SimilarTest]:
    """Похожие прошлые тесты: по главной метрике и по команде (H2–H4)."""
    test = await get_test(session, company_id=company_id, test_id=test_id)
    found = await repo.similar_tests(
        session,
        company_id,
        metric_id=test.primary_metric_id,
        team_id=test.team_id,
        exclude=test_id,
        limit=limit,
    )
    similar: list[SimilarTest] = []
    for other in found:
        version = await current_plan(session, test=other)
        similar.append(
            SimilarTest(
                test=other,
                same_metric=other.primary_metric_id == test.primary_metric_id,
                same_team=other.team_id == test.team_id,
                expected_effect=(version.answers or {}).get("expected_effect") if version else None,
                plan_number=version.number if version else None,
            )
        )
    return similar


async def analysis_plan(
    session: AsyncSession, *, test: Test, plan: dict[str, Any], answers: dict[str, Any]
) -> dict[str, Any]:
    """Метод и поправки для этой версии (`analysis/comparisons.py`).

    Тип метрики берётся из каталога сейчас и застывает в версии: поменяют тип
    после одобрения — тест всё равно посчитают так, как его одобрили.
    """
    if test.primary_metric_id is None:
        return {}
    roles = [(test.primary_metric_id, comparisons.Role.PRIMARY)]
    for name, role in (
        ("secondary_metric_ids", comparisons.Role.SECONDARY),
        ("guardrail_metric_ids", comparisons.Role.GUARDRAIL),
    ):
        roles += [(uuid.UUID(str(metric_id)), role) for metric_id in plan.get(name) or ()]
    metrics: list[comparisons.MetricRef] = []
    for metric_id, role in roles:
        try:
            metric = await catalog.get_metric(
                session, company_id=test.company_id, metric_id=metric_id
            )
        except NotFoundError:
            continue
        metrics.append(comparisons.MetricRef(str(metric.id), str(metric.metric_type), role))
    variants = plan.get("variants", answers.get("variants"))
    return comparisons.build(metrics, variants=_variants(variants))


def _variants(value: Any) -> int | None:
    """Число вариантов: в плане — число, в ответе ассистенту — бывает и текстом."""
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def _check_metric(
    session: AsyncSession, *, company_id: uuid.UUID, metric_id: uuid.UUID
) -> None:
    """Главная метрика — только из каталога и только живая (S7).

    Предложенную метрику выбрать нельзя: она ещё не принята аналитиком, и SQL
    у неё может не быть вовсе. Статус SQL здесь не проверяется — тест можно
    проектировать, пока аналитик подписывает запрос (предупреждение на S9).
    """
    metric = await catalog.get_metric(session, company_id=company_id, metric_id=metric_id)
    if metric.status != "active":
        raise ConflictError("metric_not_usable")
