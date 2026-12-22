"""Одобрение и возврат вывода (S12; этап 8, шаг 4; R5, V7).

Проверяет тот же аналитик, что подписал действующий план, если он ещё в пуле
одобряющих команды; ушёл — любой одобряющий команды, кроме автора (как
подтверждение отклонений, `review.plan_signers`). Автор свой вывод не
одобряет: это держат и сервис, и триггер базы.

Подпись ставится под конкретным прогоном: аналитик одобряет те числа, что
видел на экране. Пришёл новый анализ — старая подпись к нему не относится.

- **Одобрить** → `concluded`, письмо автору: пора решать (S14). Вердикт
  «выкатывать» после досрочной остановки — только с явным подтверждением
  аналитика (S12, «Проверки»).
- **Вернуть с вопросом** → `conclusion_returned`, письмо автору: S11a, где
  вопрос виден и человеку, и ассистенту; повторный анализ снова придёт на
  проверку вывода.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, ForbiddenError, register_messages
from verdict.modules.analysis import extra, service
from verdict.modules.analysis.models import AnalysisRun
from verdict.modules.tests import letters, review, transitions
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import (
    Approval,
    ApprovalDecision,
    ApprovalKind,
    Test,
    TestStatus,
)

register_messages(
    {
        "conclusion_not_in_review": {
            "ru": "Вывод сейчас не на проверке.",
            "en": "The conclusion is not in review now.",
        },
        "conclusion_stale": {
            "ru": "Пришёл новый анализ: обновите отчёт и проверьте его числа.",
            "en": "A newer analysis has arrived: reload the report and check its numbers.",
        },
        "conclusion_not_reviewer": {
            "ru": "Вывод проверяет аналитик, одобривший план.",
            "en": "The conclusion is reviewed by the analyst who approved the plan.",
        },
        "conclusion_early_ship": {
            "ru": "Тест остановлен досрочно: «выкатывать» нужно подтвердить явно.",
            "en": "The test was stopped early: confirm the ship verdict explicitly.",
        },
    }
)

EARLY = "stopped_early"


@dataclass(frozen=True, slots=True)
class Standing:
    """Кто проверяет вывод и может ли текущий человек решить (S12)."""

    reviewer_ids: list[uuid.UUID]
    can_decide: bool
    # «Выкатывать» после досрочной остановки: кнопке нужно явное подтверждение.
    needs_early_confirmation: bool


async def standing(
    session: AsyncSession, *, test: Test, run: AnalysisRun, actor_id: uuid.UUID
) -> Standing:
    reviewers = await review.plan_signers(session, test=test)
    return Standing(
        reviewer_ids=reviewers,
        can_decide=(
            TestStatus(test.status) is TestStatus.CONCLUSION_REVIEW
            and actor_id != test.author_id
            and actor_id in reviewers
        ),
        needs_early_confirmation=early_ship(run),
    )


def early_ship(run: AnalysisRun) -> bool:
    verdict: dict[str, Any] = dict((run.results or {}).get("verdict") or {})
    return verdict.get("code") == "ship" and EARLY in (verdict.get("caveats") or ())


async def approve(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    comment: str = "",
    confirm_early_ship: bool = False,
) -> Approval:
    """«Одобрить вывод» → `concluded`, автору — «пора решать»."""
    test, run = await _open(
        session, company_id=company_id, actor_id=actor_id, test_id=test_id, run_id=run_id
    )
    if early_ship(run) and not confirm_early_ship:
        raise ConflictError("conclusion_early_ship")
    approval = await _sign(
        session,
        test=test,
        run=run,
        actor_id=actor_id,
        decision=ApprovalDecision.APPROVED,
        comment=comment.strip(),
    )
    await transitions.move(
        session,
        test=test,
        target=TestStatus.CONCLUDED,
        actor_id=actor_id,
        details={"analysis_run_id": str(run.id), "early_ship_confirmed": early_ship(run)},
    )
    await letters.conclusion_decided(session, test=test, approval=approval)
    return approval


async def send_back(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    comment: str,
) -> Approval:
    """«Вернуть с вопросом» → `conclusion_returned`: автор отвечает повторным анализом."""
    text = comment.strip()
    if not text:
        raise ConflictError("return_comment_required")
    test, run = await _open(
        session, company_id=company_id, actor_id=actor_id, test_id=test_id, run_id=run_id
    )
    approval = await _sign(
        session,
        test=test,
        run=run,
        actor_id=actor_id,
        decision=ApprovalDecision.RETURNED,
        comment=text,
    )
    await transitions.move(
        session,
        test=test,
        target=TestStatus.CONCLUSION_RETURNED,
        actor_id=actor_id,
        details={"analysis_run_id": str(run.id)},
    )
    await letters.conclusion_decided(session, test=test, approval=approval)
    return approval


async def history(session: AsyncSession, *, test: Test) -> list[Approval]:
    """Решения по выводу, сверху последнее: возвраты с вопросами и одобрение."""
    return [
        approval
        for approval in await review.list_approvals(
            session, company_id=test.company_id, test_id=test.id
        )
        if approval.kind == ApprovalKind.CONCLUSION
    ]


async def open_question(session: AsyncSession, *, test: Test) -> Approval | None:
    """Вопрос, с которым вывод вернули, — пока на него отвечают повторным анализом."""
    if TestStatus(test.status) is not TestStatus.CONCLUSION_RETURNED:
        return None
    for approval in await history(session, test=test):
        return approval if approval.decision == ApprovalDecision.RETURNED else None
    return None


async def _open(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> tuple[Test, AnalysisRun]:
    test = await tests.lock_test(session, company_id=company_id, test_id=test_id)
    if TestStatus(test.status) is not TestStatus.CONCLUSION_REVIEW:
        raise ConflictError("conclusion_not_in_review")
    if actor_id == test.author_id:
        raise ForbiddenError("own_test_review")
    if actor_id not in await review.plan_signers(session, test=test):
        raise ForbiddenError("conclusion_not_reviewer")
    run = await extra.latest_analysis(session, company_id=company_id, test_id=test_id)
    if run is None or run.id != run_id:
        # Подписать можно только то, что видел: прогон на экране — последний.
        raise ConflictError("conclusion_stale")
    return test, run


async def _sign(
    session: AsyncSession,
    *,
    test: Test,
    run: AnalysisRun,
    actor_id: uuid.UUID,
    decision: ApprovalDecision,
    comment: str,
) -> Approval:
    version = await service.plan_version(session, run=run)
    return await review.record_decision(
        session,
        test=test,
        version=version,
        actor_id=actor_id,
        decision=decision,
        comment=comment,
        kind=ApprovalKind.CONCLUSION,
        analysis_run_id=run.id,
    )
