"""Единственное место, где меняется статус теста (раздел 5, CLAUDE.md).

Правило простое: сервисы не присваивают `test.status` — они зовут `move`.
Иначе тринадцать статусов разъедутся по восьми модулям, и «можно ли отсюда
туда» придётся искать по всему коду.

Что здесь есть и чего нет:

- **Карта разрешённых переходов** — из раздела 5, целиком, включая статусы
  этапов 5–8. Этап объявляет переход, а не выдумывает его на месте.
- **Запись в журнал** на каждый переход: кто, откуда, куда (F3).
- **Права и условия** здесь не проверяются: «автор», «закреплённый
  проверяющий», «все обязательные вопросы отвечены» знает сервис, который
  вызывает переход. Смешивать карту переходов с правами — значит прятать
  матрицу раздела 16 во второе место.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.tests.models import Test, TestStatus

register_messages(
    {
        "test_bad_transition": {
            "ru": "Тест уже на другом этапе, и это действие здесь недоступно. Обновите "
            "страницу: кнопки на экране теста покажут, что можно сделать сейчас.",
            "en": "The test is already at another stage, so this action is not available. "
            "Refresh the page: the buttons on the test screen show what can be done "
            "now.",
        },
    }
)

S = TestStatus

# Раздел 5: стрелки жизненного цикла. Пустое множество — конечное состояние.
ALLOWED: dict[TestStatus, frozenset[TestStatus]] = {
    S.BACKLOG: frozenset({S.DESIGN}),
    # «Вернуть в бэклог» — действие S8: идея оказалась сырой.
    S.DESIGN: frozenset({S.DESIGN_REVIEW, S.BACKLOG}),
    S.DESIGN_RETURNED: frozenset({S.DESIGN_REVIEW, S.BACKLOG}),
    # Отзыв с проверки, пока никто не взял (S8b), и возврат аналитиком.
    S.DESIGN_REVIEW: frozenset({S.APPROVED, S.DESIGN_RETURNED, S.DESIGN}),
    S.APPROVED: frozenset({S.RUNNING}),
    S.RUNNING: frozenset({S.ANALYSIS_DUE, S.STOPPED_EARLY}),
    S.ANALYSIS_DUE: frozenset({S.ANALYSIS}),
    S.STOPPED_EARLY: frozenset({S.ANALYSIS}),
    S.ANALYSIS: frozenset({S.CONCLUSION_REVIEW}),
    S.CONCLUSION_REVIEW: frozenset({S.CONCLUDED, S.CONCLUSION_RETURNED}),
    S.CONCLUSION_RETURNED: frozenset({S.CONCLUSION_REVIEW}),
    # «Продлить» (S14): новая версия плана одобрена — тот же тест идёт дальше
    # (решение основателя, ADR-0008).
    S.CONCLUDED: frozenset({S.DECIDED, S.RUNNING}),
    S.DECIDED: frozenset(),
}


def can_move(source: TestStatus | str, target: TestStatus | str) -> bool:
    return TestStatus(target) in ALLOWED[TestStatus(source)]


async def move(
    session: AsyncSession,
    *,
    test: Test,
    target: TestStatus,
    actor_id: uuid.UUID | None,
    details: dict[str, object] | None = None,
) -> Test:
    """Перевести тест в статус `target`, если раздел 5 это разрешает."""
    source = TestStatus(test.status)
    if not can_move(source, target):
        raise ConflictError("test_bad_transition", {"from": source.value, "to": target.value})

    test.status = target
    test.status_changed_at = datetime.now(UTC)
    audit.record(
        session,
        company_id=test.company_id,
        actor_id=actor_id,
        action="test.status",
        object_type="test",
        object_id=test.id,
        details={"from": source.value, "to": target.value, **(details or {})},
    )
    return test
