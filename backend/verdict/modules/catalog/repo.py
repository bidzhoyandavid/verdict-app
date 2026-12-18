"""Доступ к таблицам каталога. Любой запрос — с фильтром по company_id."""

from __future__ import annotations

import uuid

from sqlalchemy import Text, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.catalog.models import (
    CatalogStatus,
    Metric,
    MetricVersion,
    QueryExample,
    QueryExampleVersion,
)


async def get_metric(
    session: AsyncSession, *, company_id: uuid.UUID, metric_id: uuid.UUID
) -> Metric | None:
    stmt = select(Metric).where(Metric.id == metric_id, Metric.company_id == company_id)
    return await session.scalar(stmt)


async def list_metrics(
    session: AsyncSession, company_id: uuid.UUID, *, include_archived: bool = False
) -> list[Metric]:
    stmt = select(Metric).where(Metric.company_id == company_id)
    if not include_archived:
        stmt = stmt.where(Metric.status != CatalogStatus.ARCHIVED)
    return list((await session.scalars(stmt.order_by(func.lower(Metric.name)))).all())


async def metric_name_taken(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    name: str,
    exclude: uuid.UUID | None = None,
) -> bool:
    stmt = select(Metric.id).where(
        Metric.company_id == company_id, func.lower(Metric.name) == name.lower()
    )
    if exclude is not None:
        stmt = stmt.where(Metric.id != exclude)
    return (await session.scalar(stmt)) is not None


async def list_metric_versions(
    session: AsyncSession, *, company_id: uuid.UUID, metric_id: uuid.UUID
) -> list[MetricVersion]:
    """Версии от новой к старой: на экране сверху последняя (S4b)."""
    stmt = (
        select(MetricVersion)
        .where(MetricVersion.metric_id == metric_id, MetricVersion.company_id == company_id)
        .order_by(MetricVersion.number.desc())
    )
    return list((await session.scalars(stmt)).all())


async def get_metric_version(
    session: AsyncSession, *, company_id: uuid.UUID, version_id: uuid.UUID
) -> MetricVersion | None:
    stmt = select(MetricVersion).where(
        MetricVersion.id == version_id, MetricVersion.company_id == company_id
    )
    return await session.scalar(stmt)


async def next_metric_version_number(session: AsyncSession, *, metric_id: uuid.UUID) -> int:
    stmt = select(func.coalesce(func.max(MetricVersion.number), 0)).where(
        MetricVersion.metric_id == metric_id
    )
    return int(await session.scalar(stmt) or 0) + 1


async def get_example(
    session: AsyncSession, *, company_id: uuid.UUID, example_id: uuid.UUID
) -> QueryExample | None:
    stmt = select(QueryExample).where(
        QueryExample.id == example_id, QueryExample.company_id == company_id
    )
    return await session.scalar(stmt)


async def list_examples(
    session: AsyncSession, company_id: uuid.UUID, *, include_archived: bool = False
) -> list[QueryExample]:
    stmt = select(QueryExample).where(QueryExample.company_id == company_id)
    if not include_archived:
        stmt = stmt.where(QueryExample.status != CatalogStatus.ARCHIVED)
    return list((await session.scalars(stmt.order_by(func.lower(QueryExample.title)))).all())


async def example_title_taken(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    title: str,
    exclude: uuid.UUID | None = None,
) -> bool:
    stmt = select(QueryExample.id).where(
        QueryExample.company_id == company_id, func.lower(QueryExample.title) == title.lower()
    )
    if exclude is not None:
        stmt = stmt.where(QueryExample.id != exclude)
    return (await session.scalar(stmt)) is not None


async def list_example_versions(
    session: AsyncSession, *, company_id: uuid.UUID, example_id: uuid.UUID
) -> list[QueryExampleVersion]:
    stmt = (
        select(QueryExampleVersion)
        .where(
            QueryExampleVersion.example_id == example_id,
            QueryExampleVersion.company_id == company_id,
        )
        .order_by(QueryExampleVersion.number.desc())
    )
    return list((await session.scalars(stmt)).all())


async def get_example_version(
    session: AsyncSession, *, company_id: uuid.UUID, version_id: uuid.UUID
) -> QueryExampleVersion | None:
    stmt = select(QueryExampleVersion).where(
        QueryExampleVersion.id == version_id, QueryExampleVersion.company_id == company_id
    )
    return await session.scalar(stmt)


async def next_example_version_number(session: AsyncSession, *, example_id: uuid.UUID) -> int:
    stmt = select(func.coalesce(func.max(QueryExampleVersion.number), 0)).where(
        QueryExampleVersion.example_id == example_id
    )
    return int(await session.scalar(stmt) or 0) + 1


async def version_summary(
    session: AsyncSession, *, company_id: uuid.UUID
) -> dict[uuid.UUID, list[MetricVersion]]:
    """Версии всех метрик компании одним запросом — для списка S4.

    Список показывает статус SQL каждой метрики, а он считается по версиям:
    отдельный запрос на строку превратил бы каталог из тридцати метрик в
    тридцать запросов.
    """
    stmt = (
        select(MetricVersion)
        .where(MetricVersion.company_id == company_id)
        .order_by(MetricVersion.number.desc())
    )
    found: dict[uuid.UUID, list[MetricVersion]] = {}
    for version in (await session.scalars(stmt)).all():
        found.setdefault(version.metric_id, []).append(version)
    return found


async def example_version_summary(
    session: AsyncSession, *, company_id: uuid.UUID
) -> dict[uuid.UUID, list[QueryExampleVersion]]:
    """Версии всех примеров компании одним запросом — для списка S5."""
    stmt = (
        select(QueryExampleVersion)
        .where(QueryExampleVersion.company_id == company_id)
        .order_by(QueryExampleVersion.number.desc())
    )
    found: dict[uuid.UUID, list[QueryExampleVersion]] = {}
    for version in (await session.scalars(stmt)).all():
        found.setdefault(version.example_id, []).append(version)
    return found


def _like(text: str) -> str:
    # Экранируем служебные символы LIKE: иначе «%» в словах продакта ищет всё.
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def search_metrics(
    session: AsyncSession, *, company_id: uuid.UUID, query: str, limit: int
) -> list[Metric]:
    """Живые метрики по словам продакта: имя, синонимы, определение (`search_metrics`)."""
    stmt = select(Metric).where(
        Metric.company_id == company_id, Metric.status == CatalogStatus.ACTIVE
    )
    if query.strip():
        pattern = _like(query.strip())
        stmt = stmt.where(
            or_(
                Metric.name.ilike(pattern, escape="\\"),
                Metric.definition.ilike(pattern, escape="\\"),
                func.lower(func.cast(Metric.aliases, Text)).like(func.lower(pattern)),
            )
        )
    return list((await session.scalars(stmt.order_by(func.lower(Metric.name)).limit(limit))).all())


async def search_examples(
    session: AsyncSession, *, company_id: uuid.UUID, query: str, limit: int
) -> list[QueryExample]:
    stmt = select(QueryExample).where(
        QueryExample.company_id == company_id, QueryExample.status == CatalogStatus.ACTIVE
    )
    if query.strip():
        stmt = stmt.where(QueryExample.title.ilike(_like(query.strip()), escape="\\"))
    return list(
        (await session.scalars(stmt.order_by(func.lower(QueryExample.title)).limit(limit))).all()
    )
