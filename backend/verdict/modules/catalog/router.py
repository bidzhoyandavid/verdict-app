"""API каталога метрик: /api/v1/catalog/* (S4, S4b).

Компания берётся из сессии, никогда из запроса. Права — зависимостью из
матрицы раздела 16. В хранилище клиента api не ходит: проверку на данных
выполняет воркер, экран ждёт её результата, как и «Тест подключения» на S3.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from verdict.modules.auth.deps import AppSettings, DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.catalog import check as catalog_check
from verdict.modules.catalog import repo, service, tasks
from verdict.modules.catalog.models import Metric, MetricVersion
from verdict.modules.catalog.schemas import (
    CheckIn,
    CheckRunOut,
    MetricCardOut,
    MetricIn,
    MetricOut,
    MetricsOut,
    SqlVersionIn,
    VersionOut,
)
from verdict.modules.catalog.service import MetricDraft, SqlDraft
from verdict.modules.org.deps import requires, requires_any
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import Permission, can
from verdict.modules.warehouse import runner
from verdict.modules.warehouse.models import QueryRun, QueryStatus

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


def _run_out(run: QueryRun, *, needs_confirmation: bool | None = None) -> CheckRunOut:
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
    await session.commit()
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
    await session.commit()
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
    return _run_out(verdict.run, needs_confirmation=verdict.needs_confirmation)


@router.get("/checks/{run_id}", response_model=CheckRunOut)
async def get_check(run_id: uuid.UUID, session: DbSession, principal: ViewCatalog) -> CheckRunOut:
    """Итог проверки: оценка, статус и агрегаты. Строк ответа здесь нет."""
    run = await runner.get_run(session, company_id=principal.user.company_id, run_id=run_id)
    return _run_out(run)


@router.post("/checks/{run_id}/confirm", response_model=CheckRunOut)
async def confirm_check(
    run_id: uuid.UUID, session: DbSession, principal: ConfirmCost
) -> CheckRunOut:
    """«Подтверждаю» для запроса выше лимита (правило 15.1): в очередь после этого."""
    run = await runner.confirm(
        session,
        company_id=principal.user.company_id,
        confirmed_by=principal.user.id,
        run_id=run_id,
    )
    await session.commit()
    await tasks.check_later(run.id)
    return _run_out(run, needs_confirmation=False)


@router.post("/checks/{run_id}/refuse", response_model=CheckRunOut)
async def refuse_check(
    run_id: uuid.UUID, session: DbSession, principal: ConfirmCost
) -> CheckRunOut:
    """Человек отказался платить: запрос остаётся в журнале отклонённым."""
    run = await runner.refuse(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        run_id=run_id,
    )
    await session.commit()
    return _run_out(run, needs_confirmation=False)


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
