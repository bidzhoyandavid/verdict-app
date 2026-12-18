"""Задача на разработку из одобренного плана (S16, N9; MVP — копирование).

Текст пишут ассистент и люди, параметры эксперимента — только код: они берутся
из действующего плана при каждом чтении и в задаче не хранятся. Иначе после
изменения плана разработка получила бы задачу с прежними долями.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.tests import launch, letters, plan_diff, repo, service
from verdict.modules.tests.models import DevTask, Test, TestPlanVersion, TestStatus

register_messages(
    {
        "dev_task_stale": {
            "ru": "Задачу уже изменили: обновите её и внесите правку снова.",
            "en": "The task has changed meanwhile: reload it and edit again.",
        },
        "dev_task_bad_flag": {
            "ru": "Ключ флага: латинские буквы, цифры, точка, дефис и подчёркивание.",
            "en": "Flag key: Latin letters, digits, dots, hyphens and underscores.",
        },
        "dev_task_unchanged": {
            "ru": "В задаче ничего не изменилось.",
            "en": "Nothing in the task has changed.",
        },
    }
)

SECTIONS = ("summary", "logging", "acceptance")
FIELDS = frozenset({"flag_key", *SECTIONS})
# Их правка меняет то, по чему аналитик потом посчитает тест (S16).
WATCHED = ("logging", "acceptance")
MAX_LENGTH = 8000
_FLAG = re.compile(r"[A-Za-z0-9_.\-]{1,100}")


@dataclass(frozen=True, slots=True)
class DevTaskView:
    """Задача и параметры действующего плана. `task` пуст, пока её не начали."""

    task: DevTask | None
    parameters: dict[str, Any]
    # План изменили после последней правки текста: его стоит перечитать.
    outdated: bool


async def view(session: AsyncSession, *, test: Test) -> DevTaskView:
    task = await repo.get_dev_task(session, company_id=test.company_id, test_id=test.id)
    plan = await service.current_plan(session, test=test)
    return DevTaskView(
        task=task,
        parameters=parameters(test, plan) if plan and test.approved_version_id else {},
        outdated=task is not None and task.plan_version_id != test.approved_version_id,
    )


def parameters(test: Test, plan: TestPlanVersion) -> dict[str, Any]:
    """Параметры эксперимента из плана — то, что модель не пересказывает."""
    values = plan_diff.merged_fields(plan)
    variants = int(values.get("variants") or 2)
    shares = values.get("shares") or (plan.estimate or {}).get("shares")
    return {
        "platform": test.platform,
        "variants": variants,
        # Пустые доли в плане означают «поровну», так же их считает предрасчёт.
        "shares": list(shares or [1 / variants] * variants),
        "randomization_unit": values.get("randomization_unit"),
        "audience": values.get("audience") or test.audience,
        "exclusions": values.get("exclusions") or "",
        "duration_days": launch.duration_of(plan),
        "planned_start": test.planned_start.isoformat() if test.planned_start else None,
        "plan_version": plan.number,
    }


async def save(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    revision: int,
    fields: dict[str, str],
    by_assistant: bool = False,
) -> DevTask:
    """Правка задачи человеком или ассистентом: приходит только то, что меняют.

    `revision` — редакция, которую видел пишущий; 0 — задачи ещё нет. Шаг
    ассистента длится минутами, и без неё он затёр бы правку человека.
    """
    test = await launch.lock_managed(
        session, company_id=company_id, actor_id=actor_id, test_id=test_id
    )
    in_force = test.approved_version_id
    if TestStatus(test.status) is not TestStatus.APPROVED or in_force is None:
        raise ConflictError("test_not_approved")
    task = await repo.get_dev_task(session, company_id=company_id, test_id=test_id)
    if revision != (task.revision if task else 0):
        raise ConflictError("dev_task_stale")

    wanted = {name: text.strip() for name, text in fields.items() if name in FIELDS}
    flag = wanted.get("flag_key")
    if flag and not _FLAG.fullmatch(flag):
        raise ConflictError("dev_task_bad_flag")
    if task is None:
        task = DevTask(
            test_id=test_id,
            company_id=company_id,
            flag_key="",
            summary="",
            logging="",
            acceptance="",
            revision=0,
        )
    changed = [name for name, text in wanted.items() if text != getattr(task, name)]
    # Пересмотрели после смены плана и оставили как есть — тоже правка.
    if not changed and task.plan_version_id == in_force:
        raise ConflictError("dev_task_unchanged")

    for name in changed:
        setattr(task, name, wanted[name])
    task.revision += 1
    task.plan_version_id = in_force
    task.updated_by = actor_id
    session.add(task)
    await session.flush()
    audit.record(
        session,
        company_id=company_id,
        actor_id=actor_id,
        action="test.dev_task.update",
        object_type="dev_task",
        object_id=task.id,
        details={
            "test_id": str(test_id),
            "fields": sorted(changed),
            "by_assistant": by_assistant,
        },
    )
    watched = [name for name in WATCHED if name in changed]
    if watched and not by_assistant and actor_id != test.reviewer_id:
        await letters.dev_task_edited(session, test=test, actor_id=actor_id, sections=watched)
    return task
