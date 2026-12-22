"""API каталога метрик: /api/v1/catalog/* (S4, S4b).

Компания берётся из сессии, никогда из запроса. Права — зависимостью из
матрицы раздела 16. В хранилище клиента api не ходит: проверку на данных
выполняет воркер, экран ждёт её результата, как и «Тест подключения» на S3.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from verdict.core.errors import NotFoundError, RequestLocale, error_text
from verdict.modules.auth.deps import AppSettings, DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.catalog import check as catalog_check
from verdict.modules.catalog import repo, service, tasks
from verdict.modules.catalog.models import (
    Metric,
    MetricVersion,
    QueryExample,
    QueryExampleVersion,
)
from verdict.modules.catalog.schemas import (
    CheckIn,
    CheckRunOut,
    DeclineIn,
    DiffOut,
    ExampleCardOut,
    ExampleIn,
    ExampleOut,
    ExamplesOut,
    ExampleVersionIn,
    ExampleVersionOut,
    MetricCardOut,
    MetricIn,
    MetricOut,
    MetricsOut,
    ProposeExampleIn,
    RenameIn,
    SqlVersionIn,
    VersionOut,
)
from verdict.modules.catalog.service import MetricDraft, SqlDraft
from verdict.modules.notify import service as notify
from verdict.modules.org.deps import requires, requires_any
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import Permission, can
from verdict.modules.warehouse import runner
from verdict.modules.warehouse.models import QueryRun, QuerySource, QueryStatus

router = APIRouter(prefix="/catalog", tags=["catalog"])

# Каталог правят владелец и аналитик, продакт — предлагает (раздел 16).
ManageCatalog = Annotated[Principal, Depends(requires(Permission.MANAGE_CATALOG))]
EditCatalog = Annotated[
    Principal, Depends(requires_any(Permission.MANAGE_CATALOG, Permission.PROPOSE_CATALOG))
]
# Каталог видят все, кто видит настройки компании.
ViewCatalog = Annotated[Principal, Depends(requires(Permission.VIEW_COMPANY_SETTINGS))]
# «Отметить SQL проверенным» — только аналитик: у владельца в этой строке прочерк.
VerifySql = Annotated[Principal, Depends(requires(Permission.VERIFY_CATALOG_SQL))]
# Платит за запрос компания, поэтому дорогой запрос подтверждает владелец или аналитик.
ConfirmCost = Annotated[Principal, Depends(requires(Permission.CONFIRM_QUERY_COST))]


def _version_out(version: MetricVersion) -> VersionOut:
    return VersionOut(
        id=version.id,
        number=version.number,
        sql=version.sql,
        dialect=version.dialect,
        connection_id=version.connection_id,
        params=list(version.params or []),
        created_by=version.created_by,
        created_at=version.created_at,
        verified_by=version.verified_by,
        verified_at=version.verified_at,
    )


def _metric_out(metric: Metric, versions: list[MetricVersion]) -> MetricOut:
    return MetricOut(
        id=metric.id,
        name=metric.name,
        aliases=list(metric.aliases or []),
        definition=metric.definition,
        unit=metric.unit,
        metric_type=metric.metric_type,
        direction=metric.direction,
        status=metric.status,
        sql_status=service.sql_status(versions),
        version_count=len(versions),
        created_by=metric.created_by,
        created_at=metric.created_at,
        archived_at=metric.archived_at,
    )


def _card_out(metric: Metric, versions: list[MetricVersion]) -> MetricCardOut:
    return MetricCardOut(
        **_metric_out(metric, versions).model_dump(),
        versions=[_version_out(version) for version in versions],
    )


async def _require_catalog_run(session: DbSession, principal: Principal, run_id: uuid.UUID) -> None:
    """Запрос базовых значений решают в тесте: здесь его посчитали бы без метрики теста."""
    run = await runner.get_run(session, company_id=principal.user.company_id, run_id=run_id)
    if run.source == QuerySource.BASELINE:
        raise NotFoundError()


def _run_out(run: QueryRun, *, locale: str, needs_confirmation: bool | None = None) -> CheckRunOut:
    return CheckRunOut(
        id=run.id,
        status=QueryStatus(run.status),
        object_type=run.object_type,
        object_id=run.object_id,
        estimate_rows=run.estimate_rows,
        estimate_bytes=run.estimate_bytes,
        estimate_cost=run.estimate_cost,
        over_limit=run.over_limit,
        needs_confirmation=(
            run.status == QueryStatus.NEEDS_CONFIRMATION
            if needs_confirmation is None
            else needs_confirmation
        ),
        result_rows=run.result_rows,
        result_shape=run.result_shape or {},
        result_aggregates=run.result_aggregates or {},
        elapsed_ms=run.elapsed_ms,
        error_code=run.error_code,
        error_message=error_text(run.error_code, locale),
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


def _draft(payload: MetricIn) -> MetricDraft:
    return MetricDraft(
        name=payload.name,
        unit=payload.unit,
        metric_type=payload.metric_type,
        direction=payload.direction,
        definition=payload.definition,
        aliases=list(payload.aliases),
    )


@router.get("/metrics", response_model=MetricsOut)
async def list_metrics(
    session: DbSession, principal: ViewCatalog, include_archived: bool = False
) -> MetricsOut:
    company_id = principal.user.company_id
    metrics = await repo.list_metrics(session, company_id, include_archived=include_archived)
    counts = await repo.version_summary(session, company_id=company_id)
    return MetricsOut(
        metrics=[_metric_out(metric, counts.get(metric.id, [])) for metric in metrics]
    )


@router.post("/metrics", response_model=MetricCardOut, status_code=status.HTTP_201_CREATED)
async def create_metric(
    payload: MetricIn, session: DbSession, principal: EditCatalog
) -> MetricCardOut:
    """Завести метрику. Продакт только предлагает: запись ждёт подтверждения."""
    proposed = not can(Role(principal.user.role), Permission.MANAGE_CATALOG)
    metric = await service.create_metric(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        draft=_draft(payload),
        proposed=proposed,
    )
    if proposed:
        await notify.queue_metric_check(
            session,
            company_id=metric.company_id,
            actor_id=principal.user.id,
            metric_id=metric.id,
            metric_name=metric.name,
            reason="proposed",
        )
    await session.commit()
    await notify.deliver_queued(session)
    return _card_out(metric, [])


@router.get("/metrics/{metric_id}", response_model=MetricCardOut)
async def get_metric(
    metric_id: uuid.UUID, session: DbSession, principal: ViewCatalog
) -> MetricCardOut:
    company_id = principal.user.company_id
    metric = await service.get_metric(session, company_id=company_id, metric_id=metric_id)
    versions = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    return _card_out(metric, versions)


@router.patch("/metrics/{metric_id}", response_model=MetricCardOut)
async def update_metric(
    metric_id: uuid.UUID, payload: MetricIn, session: DbSession, principal: ManageCatalog
) -> MetricCardOut:
    """Изменить описание. SQL здесь не меняется — для него версии (правило 15.2)."""
    company_id = principal.user.company_id
    metric = await service.update_metric(
        session,
        company_id=company_id,
        actor_id=principal.user.id,
        metric_id=metric_id,
        draft=_draft(payload),
    )
    await session.commit()
    versions = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    return _card_out(metric, versions)


@router.post(
    "/metrics/{metric_id}/versions",
    response_model=VersionOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_version(
    metric_id: uuid.UUID, payload: SqlVersionIn, session: DbSession, principal: ManageCatalog
) -> VersionOut:
    """Новая версия SQL. Приходит непроверенной, даже если прежнюю подписали."""
    version = await service.add_metric_version(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        metric_id=metric_id,
        draft=SqlDraft(
            sql=payload.sql, connection_id=payload.connection_id, dialect=payload.dialect
        ),
    )
    # Новая версия всегда непроверенная (15.2): аналитикам есть что проверить.
    metric = await service.get_metric(
        session, company_id=principal.user.company_id, metric_id=metric_id
    )
    await notify.queue_metric_check(
        session,
        company_id=metric.company_id,
        actor_id=principal.user.id,
        metric_id=metric.id,
        metric_name=metric.name,
        reason="new_sql",
    )
    await session.commit()
    await notify.deliver_queued(session)
    return _version_out(version)


@router.post("/metrics/{metric_id}/accept", response_model=MetricCardOut)
async def accept_metric(
    metric_id: uuid.UUID, session: DbSession, principal: ManageCatalog
) -> MetricCardOut:
    """Принять предложение продакта или ассистента (раздел 16)."""
    company_id = principal.user.company_id
    metric = await service.get_metric(session, company_id=company_id, metric_id=metric_id)
    await service.accept(session, company_id=company_id, actor_id=principal.user.id, item=metric)
    await session.commit()
    versions = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    return _card_out(metric, versions)


@router.post("/metrics/{metric_id}/archive", response_model=MetricCardOut)
async def archive_metric(
    metric_id: uuid.UUID, session: DbSession, principal: ManageCatalog
) -> MetricCardOut:
    """Мягкое удаление: версии и ссылки одобренных тестов остаются (раздел 14)."""
    company_id = principal.user.company_id
    metric = await service.get_metric(session, company_id=company_id, metric_id=metric_id)
    await service.archive(session, company_id=company_id, actor_id=principal.user.id, item=metric)
    await session.commit()
    versions = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    return _card_out(metric, versions)


@router.post(
    "/versions/{version_id}/checks",
    response_model=CheckRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_check(
    version_id: uuid.UUID,
    payload: CheckIn,
    session: DbSession,
    principal: ManageCatalog,
    settings: AppSettings,
    locale: RequestLocale,
) -> CheckRunOut:
    """Шаг 1 проверки (S4b-2): разбор и оценка. Выполняет её воркер.

    Выше лимита компании запрос не уходит в очередь: сначала человек с правом
    подтверждает цену (правило 15.1).
    """
    verdict = await catalog_check.check_metric_version(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        version_id=version_id,
        request=catalog_check.CheckRequest(
            start=payload.start,
            end=payload.end,
            experiment=payload.experiment,
            exposure=payload.exposure,
        ),
        settings=settings,
    )
    await session.commit()
    if verdict.may_run and verdict.run.status == QueryStatus.ESTIMATED:
        await tasks.check_later(verdict.run.id)
    return _run_out(verdict.run, needs_confirmation=verdict.needs_confirmation, locale=locale)


@router.get("/checks/{run_id}", response_model=CheckRunOut)
async def get_check(
    run_id: uuid.UUID, session: DbSession, principal: ViewCatalog, locale: RequestLocale
) -> CheckRunOut:
    """Итог проверки: оценка, статус и агрегаты. Строк ответа здесь нет."""
    run = await runner.get_run(session, company_id=principal.user.company_id, run_id=run_id)
    return _run_out(run, locale=locale)


@router.post("/checks/{run_id}/confirm", response_model=CheckRunOut)
async def confirm_check(
    run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
    locale: RequestLocale,
) -> CheckRunOut:
    """«Подтверждаю» для запроса выше лимита (правило 15.1): в очередь после этого."""
    await _require_catalog_run(session, principal, run_id)
    run = await runner.confirm(
        session,
        company_id=principal.user.company_id,
        confirmed_by=principal.user.id,
        run_id=run_id,
    )
    await session.commit()
    await tasks.check_later(run.id)
    return _run_out(run, needs_confirmation=False, locale=locale)


@router.post("/checks/{run_id}/refuse", response_model=CheckRunOut)
async def refuse_check(
    run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
    locale: RequestLocale,
) -> CheckRunOut:
    """Человек отказался платить: запрос остаётся в журнале отклонённым."""
    await _require_catalog_run(session, principal, run_id)
    run = await runner.refuse(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        run_id=run_id,
    )
    await session.commit()
    return _run_out(run, needs_confirmation=False, locale=locale)


@router.post("/versions/{version_id}/verify", response_model=VersionOut)
async def verify_version(
    version_id: uuid.UUID, session: DbSession, principal: VerifySql
) -> VersionOut:
    """«Отметить SQL проверенным» — только аналитик и только после проверки."""
    version = await catalog_check.verify_metric_version(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        version_id=version_id,
    )
    await session.commit()
    return _version_out(version)


# --- библиотека примеров запросов (S5, S5b) ------------------------------------------


def _example_version_out(version: QueryExampleVersion) -> ExampleVersionOut:
    return ExampleVersionOut(
        id=version.id,
        number=version.number,
        when_to_use=version.when_to_use,
        sql=version.sql,
        dialect=version.dialect,
        tables=list(version.tables or []),
        params=list(version.params or []),
        created_by=version.created_by,
        created_at=version.created_at,
        verified_by=version.verified_by,
        verified_at=version.verified_at,
    )


def _example_out(example: QueryExample, versions: list[QueryExampleVersion]) -> ExampleOut:
    return ExampleOut(
        id=example.id,
        title=example.title,
        connection_id=example.connection_id,
        status=example.status,
        sql_status=service.sql_status(versions),
        origin=example.origin or {},
        version_count=len(versions),
        tables=list(versions[0].tables or []) if versions else [],
        created_by=example.created_by,
        created_at=example.created_at,
        archived_at=example.archived_at,
    )


def _example_card_out(example: QueryExample, versions: list[QueryExampleVersion]) -> ExampleCardOut:
    return ExampleCardOut(
        **_example_out(example, versions).model_dump(),
        versions=[_example_version_out(version) for version in versions],
    )


async def _example_card(
    session: DbSession, company_id: uuid.UUID, example: QueryExample
) -> ExampleCardOut:
    versions = await repo.list_example_versions(
        session, company_id=company_id, example_id=example.id
    )
    return _example_card_out(example, versions)


@router.get("/examples", response_model=ExamplesOut)
async def list_examples(
    session: DbSession, principal: ViewCatalog, include_archived: bool = False
) -> ExamplesOut:
    company_id = principal.user.company_id
    examples = await repo.list_examples(session, company_id, include_archived=include_archived)
    versions = await repo.example_version_summary(session, company_id=company_id)
    return ExamplesOut(
        examples=[_example_out(example, versions.get(example.id, [])) for example in examples]
    )


@router.post("/examples", response_model=ExampleCardOut, status_code=status.HTTP_201_CREATED)
async def create_example(
    payload: ExampleIn, session: DbSession, principal: EditCatalog
) -> ExampleCardOut:
    """Пример заводится вместе с первой версией: пример без SQL бессмыслен."""
    proposed = not can(Role(principal.user.role), Permission.MANAGE_CATALOG)
    example, _ = await service.create_example(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        title=payload.title,
        connection_id=payload.connection_id,
        when_to_use=payload.when_to_use,
        sql=payload.sql,
        proposed=proposed,
    )
    await session.commit()
    return await _example_card(session, principal.user.company_id, example)


@router.post(
    "/examples/proposals", response_model=ExampleCardOut, status_code=status.HTTP_201_CREATED
)
async def propose_example(
    payload: ProposeExampleIn, session: DbSession, principal: ViewCatalog
) -> ExampleCardOut:
    """Точка входа M4: исправленный в тесте запрос — в библиотеку, как предложение.

    Право здесь мягче остальных нарочно: предлагать может любой, кто работает с
    тестом, а решают владелец или аналитик (раздел 16). Запись приходит со
    статусом «предложен» и сама ничего не меняет.
    """
    example, _ = await service.propose_example(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        title=payload.title,
        connection_id=payload.connection_id,
        when_to_use=payload.when_to_use,
        sql=payload.sql,
        origin=dict(payload.origin),
    )
    await session.commit()
    return await _example_card(session, principal.user.company_id, example)


@router.get("/examples/{example_id}", response_model=ExampleCardOut)
async def get_example(
    example_id: uuid.UUID, session: DbSession, principal: ViewCatalog
) -> ExampleCardOut:
    company_id = principal.user.company_id
    example = await service.get_example(session, company_id=company_id, example_id=example_id)
    return await _example_card(session, company_id, example)


@router.patch("/examples/{example_id}", response_model=ExampleCardOut)
async def rename_example(
    example_id: uuid.UUID, payload: RenameIn, session: DbSession, principal: ManageCatalog
) -> ExampleCardOut:
    """Переименовать. SQL и «когда использовать» меняются версией (правило 15.2)."""
    example = await service.rename_example(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        example_id=example_id,
        title=payload.title,
    )
    await session.commit()
    return await _example_card(session, principal.user.company_id, example)


@router.post(
    "/examples/{example_id}/versions",
    response_model=ExampleVersionOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_example_version(
    example_id: uuid.UUID,
    payload: ExampleVersionIn,
    session: DbSession,
    principal: ManageCatalog,
) -> ExampleVersionOut:
    """Новая версия: прежняя цела, одобренные тесты остаются на своей (правило 15.2)."""
    version = await service.add_example_version(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        example_id=example_id,
        when_to_use=payload.when_to_use,
        sql=payload.sql,
    )
    await session.commit()
    return _example_version_out(version)


@router.get("/examples/{example_id}/versions/{version_id}/diff", response_model=DiffOut)
async def diff_example_version(
    example_id: uuid.UUID, version_id: uuid.UUID, session: DbSession, principal: ViewCatalog
) -> DiffOut:
    """Разница с предыдущей версией (S5b). Считает её сервер: diff — не дело экрана."""
    company_id = principal.user.company_id
    await service.get_example(session, company_id=company_id, example_id=example_id)
    versions = await repo.list_example_versions(
        session, company_id=company_id, example_id=example_id
    )
    diff = service.version_diff(versions, version_id=version_id)
    return DiffOut(
        version_id=diff.version_id,
        number=diff.number,
        compared_to=diff.compared_to,
        compared_to_number=diff.compared_to_number,
        sql_diff=diff.sql_diff,
        when_to_use_diff=diff.when_to_use_diff,
    )


@router.post("/examples/{example_id}/accept", response_model=ExampleCardOut)
async def accept_example(
    example_id: uuid.UUID, session: DbSession, principal: ManageCatalog
) -> ExampleCardOut:
    company_id = principal.user.company_id
    example = await service.get_example(session, company_id=company_id, example_id=example_id)
    await service.accept(session, company_id=company_id, actor_id=principal.user.id, item=example)
    await session.commit()
    return await _example_card(session, company_id, example)


@router.post("/examples/{example_id}/decline", response_model=ExampleCardOut)
async def decline_example(
    example_id: uuid.UUID, payload: DeclineIn, session: DbSession, principal: ManageCatalog
) -> ExampleCardOut:
    """Отклонённое предложение уходит в архив, а не исчезает: это след работы."""
    company_id = principal.user.company_id
    example = await service.get_example(session, company_id=company_id, example_id=example_id)
    await service.decline(
        session,
        company_id=company_id,
        actor_id=principal.user.id,
        item=example,
        reason=payload.reason,
    )
    await session.commit()
    return await _example_card(session, company_id, example)


@router.post("/examples/{example_id}/archive", response_model=ExampleCardOut)
async def archive_example(
    example_id: uuid.UUID, session: DbSession, principal: ManageCatalog
) -> ExampleCardOut:
    company_id = principal.user.company_id
    example = await service.get_example(session, company_id=company_id, example_id=example_id)
    await service.archive(session, company_id=company_id, actor_id=principal.user.id, item=example)
    await session.commit()
    return await _example_card(session, company_id, example)


@router.post(
    "/example-versions/{version_id}/checks",
    response_model=CheckRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_example_check(
    version_id: uuid.UUID,
    payload: CheckIn,
    session: DbSession,
    principal: ManageCatalog,
    settings: AppSettings,
    locale: RequestLocale,
) -> CheckRunOut:
    """Проверка примера на данных (S5b): тот же путь, что у метрики."""
    verdict = await catalog_check.check_example_version(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        version_id=version_id,
        request=catalog_check.CheckRequest(
            start=payload.start,
            end=payload.end,
            experiment=payload.experiment,
            exposure=payload.exposure,
        ),
        settings=settings,
    )
    await session.commit()
    if verdict.may_run and verdict.run.status == QueryStatus.ESTIMATED:
        await tasks.check_later(verdict.run.id)
    return _run_out(verdict.run, needs_confirmation=verdict.needs_confirmation, locale=locale)


@router.post("/example-versions/{version_id}/verify", response_model=ExampleVersionOut)
async def verify_example_version(
    version_id: uuid.UUID, session: DbSession, principal: VerifySql
) -> ExampleVersionOut:
    """«Отметить проверенным» для примера — тоже только аналитик (раздел 16)."""
    version = await catalog_check.verify_example_version(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        version_id=version_id,
    )
    await session.commit()
    return _example_version_out(version)
