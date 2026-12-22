"""Проверка дизайна: отправка, закрепление, одобрение, возврат (T11, R5–R7, 15.4).

Отдельно от `service.py`, потому что действует здесь другой человек: там план
ведёт автор, здесь под ним подписывается аналитик. Права роли проверяет
вызывающий по матрице; «одобряющий этой команды, не автор» — отношение к
тесту, и его проверяет этот модуль.

Каждое действие сначала берёт строку теста под блокировку: «Взять в работу» от
двух аналитиков и отзыв автора в ту же секунду должны выстроиться в очередь.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, ForbiddenError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import CatalogStatus, MetricVersion
from verdict.modules.org import service as org
from verdict.modules.tests import (
    attention,
    letters,
    plan_diff,
    repo,
    schemas,
    service,
    transitions,
)
from verdict.modules.tests.models import (
    TURN_OF,
    Approval,
    ApprovalDecision,
    ApprovalKind,
    Test,
    TestPlanVersion,
    TestStatus,
    Turn,
)
from verdict.modules.tests.overlaps import OverlapLevel

register_messages(
    {
        "review_not_ready": {
            "ru": "План не готов к проверке: нужны ответы на обязательные вопросы и предрасчёт.",
            "en": "The plan is not ready for review: it needs the required answers "
            "and the estimate.",
        },
        "no_reviewers": {
            "ru": "В команде некому проверить этот тест: назначьте одобряющего, кроме автора.",
            "en": "Nobody in the team can review this test: assign an approver other than "
            "the author.",
        },
        "reviewer_not_eligible": {
            "ru": "Этот человек не может проверить тест: он не одобряющий команды или автор.",
            "en": "This person cannot review the test: not a team approver, or its author.",
        },
        "reviewer_is_fixed": {
            "ru": "Возвращённый тест проверяет тот же аналитик.",
            "en": "A returned test goes back to the same analyst.",
        },
        "own_test_review": {
            "ru": "Собственный тест проверять нельзя.",
            "en": "You cannot review your own test.",
        },
        "not_team_approver": {
            "ru": "Проверять тесты этой команды могут только её одобряющие.",
            "en": "Only this team's approvers can review its tests.",
        },
        "review_taken": {
            "ru": "Проверку уже взял аналитик.",
            "en": "An analyst has already taken this review.",
        },
        "review_assigned": {
            "ru": "Тест отправлен другому аналитику.",
            "en": "The test was sent to another analyst.",
        },
        "review_not_taken": {
            "ru": "Сначала возьмите проверку в работу.",
            "en": "Take the review first.",
        },
        "test_not_in_review": {
            "ru": "Тест сейчас не на проверке дизайна.",
            "en": "The test is not in design review.",
        },
        "plan_version_stale": {
            "ru": "План изменился, пока вы его смотрели: откройте последнюю версию.",
            "en": "The plan changed while you were looking at it: open the latest version.",
        },
        "metric_sql_not_verified": {
            "ru": "У главной метрики нет проверенного SQL: сначала проверьте его в каталоге.",
            "en": "The primary metric has no verified SQL: verify it in the catalog first.",
        },
        "plan_unchanged": {
            "ru": "В плане ничего не изменилось.",
            "en": "Nothing in the plan has changed.",
        },
        "return_comment_required": {
            "ru": "Напишите, что исправить: без комментария вернуть нельзя.",
            "en": "Say what to fix: a return needs a comment.",
        },
        "field_ref_unknown": {
            "ru": "Комментарий ссылается на поле, которого в плане нет.",
            "en": "The comment refers to a field the plan does not have.",
        },
    }
)

# Поля короткой формы (S7): аналитик видит их рядом с планом и вправе вернуть
# тест из-за гипотезы или метрики, а не только из-за полей плана.
FORM_FIELDS = frozenset(
    {"name", "change", "hypothesis", "platform", "planned_start", "primary_metric_id"}
)
REFERABLE_FIELDS = (
    frozenset(schemas.PlanDoc.model_fields) | frozenset(service.REQUIRED_ANSWERS) | FORM_FIELDS
)


async def eligible_reviewers(session: AsyncSession, *, test: Test) -> list[uuid.UUID]:
    """Пул проверки: действующие одобряющие команды, кроме автора (правило 15.4)."""
    approvers = await org.active_approver_ids(
        session, company_id=test.company_id, team_id=test.team_id
    )
    return [user_id for user_id in approvers if user_id != test.author_id]


@dataclass(frozen=True, slots=True)
class Standing:
    """Положение проверки для конкретного человека: по нему экран рисует кнопки."""

    # Кто может проверить и сколько проверок уже за ним.
    workload: dict[uuid.UUID, int]
    # Возвращённый тест уйдёт этому аналитику, выбора у автора нет (15.4).
    fixed_reviewer_id: uuid.UUID | None
    can_take: bool
    can_decide: bool


async def standing(session: AsyncSession, *, test: Test, actor_id: uuid.UUID) -> Standing:
    eligible = await eligible_reviewers(session, test=test)
    active = TestStatus(test.status) is TestStatus.DESIGN_REVIEW and actor_id in eligible
    mine = test.reviewer_id == actor_id and test.review_taken_at is not None
    load = await repo.open_reviews(session, company_id=test.company_id, user_ids=eligible)
    return Standing(
        workload={user_id: load.get(user_id, 0) for user_id in eligible},
        fixed_reviewer_id=await _fixed_reviewer(session, test=test, eligible=eligible),
        can_take=active and not mine and not _held_by_other(test, actor_id, eligible),
        can_decide=active and mine,
    )


def turn_of(test: Test, *, changing: bool = False, confirming: bool = False) -> Turn:
    """Чей ход у теста с учётом того, что ждёт поверх статуса.

    Просьбу изменить план решает любой одобряющий — ждут весь пул, в каком бы
    статусе ни был тест (15.3). Отклонения анализа подтверждает подписавший
    план (15.5): пока они ждут, ход только за ним.
    """
    if changing:
        return Turn.POOL
    status = TestStatus(test.status)
    if confirming and status is TestStatus.ANALYSIS:
        return Turn.SIGNERS
    return TURN_OF[status]


async def waiting_on(
    session: AsyncSession,
    *,
    tests: Sequence[Test],
    changing: Collection[uuid.UUID] = (),
    confirming: Collection[uuid.UUID] = (),
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """От кого ждут следующего хода (S6: «у кого сейчас» и «Ждут меня»).

    Несколько человек — пул проверки: взять может любой. Правило закрепления то
    же, что у «Взять в работу», иначе фильтр показывал бы то, чего не взять.
    `confirming` — тесты, чей анализ ждёт подтверждения (сервис анализа).
    """
    pools: dict[tuple[uuid.UUID, uuid.UUID], list[uuid.UUID]] = {}
    found: dict[uuid.UUID, list[uuid.UUID]] = {}
    for test in tests:
        asked = test.id in changing
        turn = turn_of(test, changing=asked, confirming=test.id in confirming)
        author = [test.author_id] if test.author_id else []
        if turn is Turn.NOBODY:
            found[test.id] = []
        elif turn is Turn.AUTHOR:
            found[test.id] = author
        elif turn is Turn.POOL:
            # Одобряющих читаем один раз на команду, а не на каждую карточку.
            team = (test.company_id, test.team_id)
            if team not in pools:
                pools[team] = await org.active_approver_ids(
                    session, company_id=test.company_id, team_id=test.team_id
                )
            eligible = [user_id for user_id in pools[team] if user_id != test.author_id]
            held = not asked and test.reviewer_id in eligible
            found[test.id] = [test.reviewer_id] if held and test.reviewer_id else eligible
        else:
            signers = await plan_signers(session, test=test)
            found[test.id] = signers if turn is Turn.SIGNERS else [*author, *signers]
    return found


async def list_approvals(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[Approval]:
    """Решения по тесту, сверху последнее (H1, S17)."""
    return await repo.list_approvals(session, company_id=company_id, test_id=test_id)


async def submit(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    reviewer_id: uuid.UUID | None = None,
    comment: str = "",
) -> Test:
    """«Отправить аналитику» (S8b): план фиксируется, тест уходит в пул или человеку.

    Версия замораживается здесь, а не при одобрении: аналитик должен смотреть
    на документ, который под ним не меняется.
    """
    test = await service.lock_test(session, company_id=company_id, test_id=test_id)
    service.require_author(test, actor_id)
    if TestStatus(test.status) not in service.DESIGN_STATUSES:
        raise ConflictError("test_not_in_design")
    service.require_form(test)
    version = await repo.latest_plan_version(session, company_id=company_id, test_id=test_id)
    version = require_ready(version)
    assigned = await _choose_reviewer(session, test=test, wanted=reviewer_id)
    version = await _pin_and_freeze(session, test=test, version=version, actor_id=actor_id)
    test.reviewer_id = assigned
    test.review_taken_at = None
    test.review_reminded_at = None
    test.review_comment = comment.strip()
    await transitions.move(
        session,
        test=test,
        target=TestStatus.DESIGN_REVIEW,
        actor_id=actor_id,
        details={
            "plan_version": version.number,
            "reviewer_id": str(assigned) if assigned else None,
        },
    )
    await letters.review_requested(
        session, test=test, reviewers=await eligible_reviewers(session, test=test)
    )
    return test


async def withdraw(
    session: AsyncSession, *, company_id: uuid.UUID, actor_id: uuid.UUID, test_id: uuid.UUID
) -> Test:
    """«Отозвать с проверки» (S8b): можно, пока никто не взял."""
    test = await service.lock_test(session, company_id=company_id, test_id=test_id)
    service.require_author(test, actor_id)
    _require_in_review(test)
    if test.review_taken_at is not None:
        raise ConflictError("review_taken")
    test.reviewer_id = None
    test.review_comment = ""
    return await transitions.move(
        session,
        test=test,
        target=TestStatus.DESIGN,
        actor_id=actor_id,
        details={"withdrawn": True},
    )


async def take(
    session: AsyncSession, *, company_id: uuid.UUID, actor_id: uuid.UUID, test_id: uuid.UUID
) -> Test:
    """«Взять в работу» (N14): закрепляется первый нажавший.

    Повторное нажатие тем же человеком безвредно. Тест человека, который больше
    не одобряет в этой команде, может взять другой: иначе он застрял бы навсегда.
    """
    test = await service.lock_test(session, company_id=company_id, test_id=test_id)
    _require_in_review(test)
    eligible = await require_eligible(session, test=test, actor_id=actor_id)
    if test.reviewer_id == actor_id and test.review_taken_at is not None:
        return test
    if _held_by_other(test, actor_id, eligible):
        raise ConflictError("review_taken" if test.review_taken_at else "review_assigned")

    test.reviewer_id = actor_id
    test.review_taken_at = datetime.now(UTC)
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.review.take",
        object_type="test",
        object_id=test.id,
        details={},
    )
    await letters.review_taken(session, test=test)
    return test


async def edit_plan(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
    fields: dict[str, Any],
    answers: dict[str, Any] | None = None,
    baseline_run_id: uuid.UUID | None = None,
) -> tuple[TestPlanVersion, list[plan_diff.Change]]:
    """Правка аналитика (S9b-3): новая версия с пересчётом и список «было — стало».

    Меняет план только взявший проверку (раздел 16). Отправленная автором
    версия цела: по списку изменений автор видит, что именно поправили.
    """
    test, before = await _open_review(
        session,
        company_id=company_id,
        actor_id=actor_id,
        test_id=test_id,
        version_id=version_id,
    )
    after = await service.append_edit(
        session,
        test=test,
        actor_id=actor_id,
        fields=fields,
        answers=answers,
        baseline_run_id=baseline_run_id,
    )
    await service.recompute(session, version=after)
    changes = plan_diff.compare(before, after)
    # Одни пересчитанные числа правкой не считаются, а новый запрос с тем же
    # ответом — считается: сменилось то, под чем подписываются.
    edited = {plan_diff.ChangeGroup.PLAN, plan_diff.ChangeGroup.BASELINE_SQL}
    if not any(change.group in edited for change in changes):
        raise ConflictError("plan_unchanged")
    await session.flush()
    await letters.plan_changed(session, test=test, actor_id=actor_id, changes=changes)
    return after, changes


async def find_attention(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[attention.Attention]:
    """«На что обратить внимание» (R2): собрать факты и отдать их правилам."""
    test = await service.get_test(session, company_id=company_id, test_id=test_id)
    version = await repo.latest_plan_version(session, company_id=company_id, test_id=test_id)
    metric = (
        await catalog.get_metric(session, company_id=company_id, metric_id=test.primary_metric_id)
        if test.primary_metric_id is not None
        else None
    )
    metric_version = await _metric_version(session, test=test)
    pinned = version.metric_version_id if version is not None else None
    overlapping = await service.find_overlaps(session, company_id=company_id, test_id=test_id)
    similar = await service.similar_tests(session, company_id=company_id, test_id=test_id)
    # Здесь, а не наверху модуля: проверка назначений сама спрашивает `review`,
    # кто проверяющий, и модульный импорт замкнулся бы в круг.
    from verdict.modules.tests import assignments

    plan = dict(version.plan or {}) if version else {}
    return attention.find(
        attention.Facts(
            assignments_missing=tuple(assignments.missing(plan)),
            assignment_findings=await assignments.current_findings(
                session, company_id=company_id, test_id=test_id, plan=plan
            ),
            randomization_unit=(
                plan_diff.merged_fields(version).get("randomization_unit") if version else None
            ),
            estimate=dict(version.estimate or {}) if version else {},
            metric_unit=metric.unit if metric else None,
            metric_archived=metric is not None and metric.status == CatalogStatus.ARCHIVED,
            metric_sql_verified=(
                metric_version is not None and metric_version.verified_at is not None
            ),
            metric_sql_changed=(
                pinned is not None and metric_version is not None and metric_version.id != pinned
            ),
            # Одной общей платформы мало: у веб-команды так пересекалось бы всё
            # со всем, и на блок перестали бы смотреть. То же с «той же командой»
            # у похожих тестов.
            overlaps=tuple(
                {
                    "test_id": str(item.test_id),
                    "name": item.name,
                    "reasons": [reason.value for reason in item.reasons],
                }
                for item in overlapping
                if item.level is not OverlapLevel.LOW
            ),
            similar=tuple(
                {"test_id": str(item.test.id), "name": item.test.name}
                for item in similar
                if item.same_metric
            ),
        )
    )


async def approve(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
    comment: str = "",
) -> Approval:
    """«Одобрить дизайн» (S9b-1): версия — документ, по которому пойдёт анализ.

    `version_id` — версия, которую аналитик видел на экране: подписать можно
    только то, что прочитано.
    """
    test, version = await _open_review(
        session,
        company_id=company_id,
        actor_id=actor_id,
        test_id=test_id,
        version_id=version_id,
    )
    # Аналитик сам мог убрать ответ или базовое значение своей правкой.
    require_ready(version)
    metric_version = await _metric_version(session, test=test)
    if metric_version is None or metric_version.verified_at is None:
        raise ConflictError("metric_sql_not_verified")
    version = await _pin_and_freeze(session, test=test, version=version, actor_id=actor_id)
    approval = await record_decision(
        session,
        test=test,
        version=version,
        actor_id=actor_id,
        decision=ApprovalDecision.APPROVED,
        comment=comment.strip(),
    )
    test.approved_version_id = version.id
    await transitions.move(
        session,
        test=test,
        target=TestStatus.APPROVED,
        actor_id=actor_id,
        details={"plan_version": version.number},
    )
    await letters.decided(session, test=test, approval=approval)
    return approval


async def send_back(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
    comment: str,
    field_refs: Sequence[str] = (),
) -> Approval:
    """«Вернуть с комментарием» (S9b-2): что исправить и в каких полях."""
    test, version = await _open_review(
        session,
        company_id=company_id,
        actor_id=actor_id,
        test_id=test_id,
        version_id=version_id,
    )
    text = comment.strip()
    if not text:
        raise ConflictError("return_comment_required")
    refs = list(dict.fromkeys(field_refs))
    unknown = [name for name in refs if name not in REFERABLE_FIELDS]
    if unknown:
        raise ConflictError("field_ref_unknown", {"fields": unknown})

    if version.frozen_at is None:
        await service.freeze_plan_version(
            session, company_id=company_id, actor_id=actor_id, version_id=version.id
        )
    approval = await record_decision(
        session,
        test=test,
        version=version,
        actor_id=actor_id,
        decision=ApprovalDecision.RETURNED,
        comment=text,
        field_refs=refs,
    )
    # Аналитик остаётся на карточке: к нему тест и вернётся после правок.
    test.review_taken_at = None
    await transitions.move(
        session,
        test=test,
        target=TestStatus.DESIGN_RETURNED,
        actor_id=actor_id,
        details={"plan_version": version.number},
    )
    await letters.decided(session, test=test, approval=approval)
    return approval


async def _choose_reviewer(
    session: AsyncSession, *, test: Test, wanted: uuid.UUID | None
) -> uuid.UUID | None:
    """Кому уходит тест. `None` — в пул: закрепится первый взявший."""
    eligible = await eligible_reviewers(session, test=test)
    if not eligible:
        raise ConflictError("no_reviewers")

    fixed = await _fixed_reviewer(session, test=test, eligible=eligible)
    if fixed is not None:
        if wanted is not None and wanted != fixed:
            raise ConflictError("reviewer_is_fixed")
        return fixed
    if wanted is not None and wanted not in eligible:
        raise ConflictError("reviewer_not_eligible")
    return wanted


async def _fixed_reviewer(
    session: AsyncSession, *, test: Test, eligible: Sequence[uuid.UUID]
) -> uuid.UUID | None:
    """Аналитик, вернувший тест, если он ещё вправе проверять.

    По истории, а не по `test.reviewer_id`: отзыв это поле обнуляет, а правило
    «тому же аналитику» должно его пережить.
    """
    previous = await repo.last_return(session, company_id=test.company_id, test_id=test.id)
    if previous is not None and previous.reviewer_id in eligible:
        return previous.reviewer_id
    return None


async def plan_signers(session: AsyncSession, *, test: Test) -> list[uuid.UUID]:
    """Кто подтверждает отклонения от плана при анализе (правило 15.5).

    «Проверяющий» — подписавший действующую версию плана: дизайн или его
    изменение. Ушёл из пула одобряющих — подтверждает любой действующий
    одобряющий команды, кроме автора: иначе анализ застрял бы навсегда.
    """
    eligible = await eligible_reviewers(session, test=test)
    for approval in await repo.list_approvals(session, company_id=test.company_id, test_id=test.id):
        if (
            approval.plan_version_id == test.approved_version_id
            # Подпись под выводом стоит на той же версии, но план подписывает не она.
            and approval.kind != ApprovalKind.CONCLUSION
            and approval.decision == ApprovalDecision.APPROVED
            and approval.reviewer_id in eligible
        ):
            return [approval.reviewer_id]
    return eligible


def _held_by_other(test: Test, actor_id: uuid.UUID, eligible: Sequence[uuid.UUID]) -> bool:
    """Тест за другим действующим аналитиком: выбран автором или уже взят."""
    return test.reviewer_id != actor_id and test.reviewer_id in eligible


def require_ready(version: TestPlanVersion | None) -> TestPlanVersion:
    """Обязательные ответы и предрасчёт (T3, S8b): без них подписывать нечего."""
    missing = service.missing_answers(version)
    if version is None or missing or not version.estimate:
        raise ConflictError(
            "review_not_ready",
            {"missing_answers": missing, "estimate": bool(version and version.estimate)},
        )
    return version


def _require_in_review(test: Test) -> None:
    if TestStatus(test.status) is not TestStatus.DESIGN_REVIEW:
        raise ConflictError("test_not_in_review")


async def require_eligible(
    session: AsyncSession, *, test: Test, actor_id: uuid.UUID
) -> list[uuid.UUID]:
    if actor_id == test.author_id:
        raise ForbiddenError("own_test_review")
    eligible = await eligible_reviewers(session, test=test)
    if actor_id not in eligible:
        raise ForbiddenError("not_team_approver")
    return eligible


async def require_reviewer(session: AsyncSession, *, test: Test, actor_id: uuid.UUID) -> None:
    """«Проверяющий» раздела 16: взял проверку и всё ещё вправе её вести."""
    _require_in_review(test)
    await require_eligible(session, test=test, actor_id=actor_id)
    if test.review_taken_at is None:
        raise ConflictError("review_not_taken")
    if test.reviewer_id != actor_id:
        raise ConflictError("review_taken")


async def _open_review(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
) -> tuple[Test, TestPlanVersion]:
    """Решает только взявший проверку и только о последней версии плана."""
    test = await service.lock_test(session, company_id=company_id, test_id=test_id)
    await require_reviewer(session, test=test, actor_id=actor_id)
    version = await repo.latest_plan_version(session, company_id=company_id, test_id=test_id)
    if version is None or version.id != version_id:
        raise ConflictError("plan_version_stale")
    return test, version


async def _metric_version(session: AsyncSession, *, test: Test) -> MetricVersion | None:
    """Последняя версия SQL главной метрики: её и закрепляет план (раздел 14)."""
    if test.primary_metric_id is None:
        return None
    return await catalog.latest_metric_version(
        session, company_id=test.company_id, metric_id=test.primary_metric_id
    )


async def _pin_and_freeze(
    session: AsyncSession, *, test: Test, version: TestPlanVersion, actor_id: uuid.UUID
) -> TestPlanVersion:
    """Записать в план текущую версию SQL метрики и заморозить его.

    Если замороженный план ссылается на прежний SQL (новый подписали уже во
    время проверки), ссылку в нём не правят: создаётся следующая версия.
    """
    metric_version = await _metric_version(session, test=test)
    pin = metric_version.id if metric_version is not None else None

    if version.frozen_at is None:
        version.metric_version_id = pin
    elif version.metric_version_id == pin:
        return version
    else:
        version = await service.append_version(
            session,
            test=test,
            actor_id=actor_id,
            draft=service.PlanDraft(
                plan=dict(version.plan),
                estimate=dict(version.estimate),
                answers=dict(version.answers),
                metric_version_id=pin,
                example_version_id=version.example_version_id,
                baseline_run_id=version.baseline_run_id,
            ),
        )
    return await service.freeze_plan_version(
        session, company_id=test.company_id, actor_id=actor_id, version_id=version.id
    )


async def record_decision(
    session: AsyncSession,
    *,
    test: Test,
    version: TestPlanVersion,
    actor_id: uuid.UUID,
    decision: ApprovalDecision,
    comment: str,
    field_refs: list[str] | None = None,
    kind: ApprovalKind = ApprovalKind.DESIGN,
    analysis_run_id: uuid.UUID | None = None,
) -> Approval:
    """Подпись под версией плана (у вывода — и под прогоном). Право подписывать
    проверил вызывающий."""
    approval = Approval(
        test_id=test.id,
        company_id=test.company_id,
        plan_version_id=version.id,
        reviewer_id=actor_id,
        kind=kind,
        decision=decision,
        comment=comment,
        field_refs=field_refs or [],
        analysis_run_id=analysis_run_id,
    )
    session.add(approval)
    await session.flush()
    audit.record(
        session,
        company_id=test.company_id,
        actor_id=actor_id,
        action=f"test.{kind.value}.{decision.value}",
        object_type="approval",
        object_id=approval.id,
        details={"test_id": str(test.id), "plan_version": version.number},
    )
    return approval
