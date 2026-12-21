"""Ассистент задачи на разработку (S16): инструмент записи и состояние для промпта."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError
from verdict.modules.assistant import prompt
from verdict.modules.assistant.tools import ToolCallContext
from verdict.modules.catalog import service as catalog
from verdict.modules.llm.schemas import ToolSpec
from verdict.modules.tests import devtask
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import Test, TestPlanVersion

UPDATE_DEV_TASK = ToolSpec(
    name="update_dev_task",
    description=(
        "Write sections of the development task. Pass only the sections you change: each one "
        "replaces the previous text of that section completely."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "revision": {
                "type": "integer",
                "description": "Revision of the task you have seen; 0 if there is no task yet.",
            },
            "flag_key": {
                "type": "string",
                "description": "Feature flag key: Latin letters, digits, dots, hyphens, "
                "underscores.",
            },
            "summary": {"type": "string", "description": "What to build, variant by variant."},
            "logging": {"type": "string", "description": "Required events and their fields."},
            "acceptance": {"type": "string", "description": "Acceptance criteria, as a list."},
        },
        "required": ["revision"],
    },
)


async def update_dev_task(
    session: AsyncSession, context: ToolCallContext, arguments: dict[str, Any]
) -> str:
    """Записать разделы. Параметры эксперимента сюда не передать: их ставит код."""
    if context.actor_id is None:
        raise ConflictError("launch_not_allowed")
    fields = {
        name: str(arguments[name])[: devtask.MAX_LENGTH]
        for name in sorted(devtask.FIELDS)
        if arguments.get(name) is not None
    }
    task = await devtask.save(
        session,
        company_id=context.company_id,
        actor_id=context.actor_id,
        test_id=context.test_id,
        revision=int(arguments.get("revision", 0)),
        fields=fields,
        by_assistant=True,
    )
    return json.dumps({"saved": sorted(fields), "revision": task.revision})


async def prompt_state(
    session: AsyncSession, *, test: Test, plan: TestPlanVersion
) -> prompt.DevTaskState:
    """Что нужно для задачи: параметры, нынешний текст и SQL метрик — по нему
    видно, какие события и поля обязаны логироваться."""
    found = await devtask.view(session, test=test)
    task = found.task
    return prompt.DevTaskState(
        parameters=found.parameters,
        revision=task.revision if task else 0,
        sections={name: getattr(task, name) for name in sorted(devtask.FIELDS)} if task else {},
        metrics=await _metrics(session, test=test, plan=plan),
    )


async def _metrics(
    session: AsyncSession, *, test: Test, plan: TestPlanVersion
) -> list[dict[str, Any]]:
    wanted = [("primary", test.primary_metric_id)]
    wanted += [("secondary", item) for item in (plan.plan or {}).get("secondary_metric_ids") or []]
    wanted += [("guardrail", item) for item in (plan.plan or {}).get("guardrail_metric_ids") or []]
    found = []
    for role, metric_id in wanted:
        if metric_id is None:
            continue
        key = tests.as_uuid(metric_id)
        metric = await catalog.get_metric(session, company_id=test.company_id, metric_id=key)
        # Главная — по версии SQL, под которой подписались, а не по последней.
        if role == "primary" and plan.metric_version_id is not None:
            version = await catalog.get_metric_version(
                session, company_id=test.company_id, version_id=plan.metric_version_id
            )
        else:
            latest = await catalog.latest_metric_version(
                session, company_id=test.company_id, metric_id=key
            )
            if latest is None:
                found.append({"role": role, "name": metric.name, "definition": metric.definition})
                continue
            version = latest
        found.append(
            {
                "role": role,
                "name": metric.name,
                "definition": metric.definition,
                "sql": version.sql,
            }
        )
    return found
