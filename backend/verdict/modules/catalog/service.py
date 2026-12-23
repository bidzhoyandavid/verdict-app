"""Публичный интерфейс модуля catalog: метрики, примеры запросов, их версии.

Другие модули ходят сюда, а не в таблицы каталога (правило модульного монолита).
Права проверяет вызывающий по матрице раздела 16 — сервис не сравнивает роли.
"""

from __future__ import annotations

import difflib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.catalog import contract, repo
from verdict.modules.catalog.models import (
    CatalogStatus,
    Metric,
    MetricDirection,
    MetricType,
    MetricUnit,
    MetricVersion,
    QueryExample,
    QueryExampleVersion,
    SqlStatus,
)
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse import sqlguard, template
from verdict.modules.warehouse.models import Driver

register_messages(
    {
        "metric_name_taken": {
            "ru": "Метрика с таким названием уже есть. Найдите её в каталоге или выберите "
            "другое название.",
            "en": "A metric with this name already exists. Find it in the catalog or choose "
            "another name.",
        },
        "example_title_taken": {
            "ru": "Пример с таким названием уже есть.",
            "en": "An example with this title already exists.",
        },
        "catalog_archived": {
            "ru": "Запись в архиве: её нельзя менять.",
            "en": "This item is archived and cannot be changed.",
        },
        "catalog_not_proposed": {
            "ru": "Эта запись не ждёт подтверждения.",
            "en": "This item is not waiting for approval.",
        },
        "dialect_required": {
            "ru": "Выберите подключение или диалект SQL.",
            "en": "Choose a connection or a SQL dialect.",
        },
        "sql_unchanged": {
            "ru": "SQL не изменился — новая версия не нужна.",
            "en": "The SQL has not changed: a new version is not needed.",
        },
        "sql_required": {
            "ru": "Введите SQL.",
            "en": "Enter the SQL.",
        },
    }
)


@dataclass(frozen=True, slots=True)
class MetricDraft:
    """Поля формы S4b-1, кроме SQL: SQL живёт в версии."""

    name: str
    unit: MetricUnit
    metric_type: MetricType
    direction: MetricDirection
    definition: str = ""
    aliases: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SqlDraft:
    """Новая версия SQL: текст плюс то, в каком диалекте его читать."""

    sql: str
    connection_id: uuid.UUID | None = None
    dialect: str = ""


class Versioned(Protocol):
    """Общее у версии метрики и версии примера: номер и подпись аналитика."""

    number: int
    verified_at: datetime | None


def sql_status(versions: Sequence[Versioned]) -> SqlStatus:
    """Статус SQL для S4 и S5: вывод из версий, а не колонка.

    Проверенной считается последняя версия: если после проверки SQL меняли,
    метрика снова «нужна проверка» (правило 15.2), а прежняя версия цела.
    """
    if not versions:
        return SqlStatus.NO_SQL
    latest = max(versions, key=lambda version: version.number)
    return SqlStatus.VERIFIED if latest.verified_at is not None else SqlStatus.NEEDS_CHECK


def _clean_aliases(aliases: Sequence[str]) -> list[str]:
    seen: dict[str, None] = {}
    for alias in aliases:
        text = alias.strip()
        if text:
            seen.setdefault(text, None)
    return list(seen)


async def _dialect_of(
    session: AsyncSession, *, company_id: uuid.UUID, draft: SqlDraft
) -> tuple[str, uuid.UUID | None]:
    """Диалект версии: от подключения, если оно выбрано.

    Без подключения SQL написать можно (S4, особое состояние «без подключения»),
    но диалект всё равно нужен: иначе разбор запроса не на чем основать.
    """
    if draft.connection_id is None:
        if not draft.dialect:
            raise ConflictError("dialect_required")
        return draft.dialect, None
    connection = await warehouse.get_connection(
        session, company_id=company_id, connection_id=draft.connection_id
    )
    return connection.driver, connection.id


def check_metric_sql(sql: str, *, metric_type: MetricType | str, driver: Driver) -> None:
    """Договор SQL метрики (строка на единицу) — для чужих модулей: правка SQL
    при анализе обязана держать тот же договор, что и версия в каталоге."""
    contract.require_columns(sql, metric_type=metric_type, driver=driver)


def _require_live(item: Metric | QueryExample) -> None:
    if item.status == CatalogStatus.ARCHIVED:
        raise ConflictError("catalog_archived")


# --- метрики (M1, M2) ----------------------------------------------------------------


async def create_metric(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    draft: MetricDraft,
    proposed: bool = False,
) -> Metric:
    """Завести метрику. `proposed` — предложение продакта (раздел 16)."""
    name = draft.name.strip()
    if await repo.metric_name_taken(session, company_id=company_id, name=name):
        raise ConflictError("metric_name_taken")

    metric = Metric(
        company_id=company_id,
        name=name,
        aliases=_clean_aliases(draft.aliases),
        definition=draft.definition.strip(),
        unit=draft.unit,
        metric_type=draft.metric_type,
        direction=draft.direction,
        status=CatalogStatus.PROPOSED if proposed else CatalogStatus.ACTIVE,
        created_by=actor_id,
    )
    session.add(metric)
    await session.flush()
    audit.record(
        session,
        action="catalog.metric.created",
        object_type="metric",
        object_id=metric.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"name": metric.name, "status": metric.status},
    )
    return metric


async def get_metric(
    session: AsyncSession, *, company_id: uuid.UUID, metric_id: uuid.UUID
) -> Metric:
    metric = await repo.get_metric(session, company_id=company_id, metric_id=metric_id)
    if metric is None:
        raise NotFoundError()
    return metric


async def update_metric(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    metric_id: uuid.UUID,
    draft: MetricDraft,
) -> Metric:
    """Изменить описание метрики. SQL здесь не меняется — для него версии."""
    metric = await get_metric(session, company_id=company_id, metric_id=metric_id)
    _require_live(metric)
    name = draft.name.strip()
    if await repo.metric_name_taken(session, company_id=company_id, name=name, exclude=metric_id):
        raise ConflictError("metric_name_taken")

    metric.name = name
    metric.aliases = _clean_aliases(draft.aliases)
    metric.definition = draft.definition.strip()
    metric.unit = draft.unit
    metric.metric_type = draft.metric_type
    metric.direction = draft.direction
    await session.flush()
    audit.record(
        session,
        action="catalog.metric.updated",
        object_type="metric",
        object_id=metric.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"name": metric.name},
    )
    return metric


async def add_metric_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    metric_id: uuid.UUID,
    draft: SqlDraft,
) -> MetricVersion:
    """Новая версия эталонного SQL (правило 15.2).

    Прежняя версия не трогается: на неё ссылаются одобренные планы тестов.
    Новая приходит непроверенной, даже если прежнюю проверял аналитик.

    Параметры шаблона определяет разбор (`warehouse/template.py`), а не автор
    формы: опечатка в `{strat}` — отказ здесь, при сохранении, а не через
    неделю при проверке на данных.
    """
    metric = await get_metric(session, company_id=company_id, metric_id=metric_id)
    _require_live(metric)
    sql = draft.sql.strip()
    if not sql:
        raise ConflictError("sql_required")

    existing = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    if existing and existing[0].sql == sql:
        raise ConflictError("sql_unchanged")

    params = template.find_params(sql)
    dialect, connection_id = await _dialect_of(session, company_id=company_id, draft=draft)
    # Договор строки на единицу — при сохранении: иначе автор узнает о нём только
    # при проверке на данных, а без подключения — и вовсе при анализе.
    if dialect in Driver.__members__.values():
        contract.require_columns(sql, metric_type=metric.metric_type, driver=Driver(dialect))
    version = MetricVersion(
        metric_id=metric.id,
        company_id=company_id,
        number=await repo.next_metric_version_number(session, metric_id=metric.id),
        sql=sql,
        dialect=dialect,
        connection_id=connection_id,
        params=list(params),
        created_by=actor_id,
    )
    session.add(version)
    await session.flush()
    audit.record(
        session,
        action="catalog.metric.version_added",
        object_type="metric_version",
        object_id=version.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"metric_id": str(metric.id), "number": version.number},
    )
    return version


async def get_metric_version(
    session: AsyncSession, *, company_id: uuid.UUID, version_id: uuid.UUID
) -> MetricVersion:
    version = await repo.get_metric_version(session, company_id=company_id, version_id=version_id)
    if version is None:
        raise NotFoundError()
    return version


EXPOSURE_PLACEHOLDER = contract.EXPOSURE_PLACEHOLDER


def detected_tables(sql: str, *, driver: Driver, default_schema: str = "") -> list[str]:
    """Таблицы примера — из разбора запроса, а не из рук автора (S5b).

    Разбирается текст с подставленными значениями: `{start}` не разберёт ни
    один диалект. Видимость таблиц здесь не проверяется — `{exposure}` ещё не
    выбран, а перед выполнением её всё равно проверит `sqlguard.check`.
    """
    rendered = template.render(
        sql, driver=driver, values=contract.sample_values(), default_schema=default_schema
    )
    checked = sqlguard.read_only(
        rendered.sql_for_guard, driver=driver, default_schema=default_schema
    )
    return [
        f"{table.schema}.{table.name}".strip(".")
        for table in checked.tables
        if table.name != EXPOSURE_PLACEHOLDER
    ]


# --- примеры запросов (M3, M4) -------------------------------------------------------


async def create_example(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    title: str,
    connection_id: uuid.UUID,
    when_to_use: str,
    sql: str,
    proposed: bool = False,
    origin: dict[str, Any] | None = None,
) -> tuple[QueryExample, QueryExampleVersion]:
    """Завести пример вместе с первой версией: пример без SQL бессмыслен."""
    clean_title = title.strip()
    if await repo.example_title_taken(session, company_id=company_id, title=clean_title):
        raise ConflictError("example_title_taken")
    if not sql.strip():
        raise ConflictError("sql_required")
    params = template.find_params(sql)

    connection = await warehouse.get_connection(
        session, company_id=company_id, connection_id=connection_id
    )
    example = QueryExample(
        company_id=company_id,
        title=clean_title,
        connection_id=connection.id,
        status=CatalogStatus.PROPOSED if proposed else CatalogStatus.ACTIVE,
        origin=origin or {},
        created_by=actor_id,
    )
    session.add(example)
    await session.flush()
    version = QueryExampleVersion(
        example_id=example.id,
        company_id=company_id,
        number=1,
        when_to_use=when_to_use.strip(),
        sql=sql.strip(),
        dialect=connection.driver,
        tables=detected_tables(
            sql,
            driver=Driver(connection.driver),
            default_schema=warehouse.default_schema_of(connection),
        ),
        params=list(params),
        created_by=actor_id,
    )
    session.add(version)
    await session.flush()
    audit.record(
        session,
        action="catalog.example.created",
        object_type="query_example",
        object_id=example.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"title": example.title, "status": example.status},
    )
    return example, version


async def get_example(
    session: AsyncSession, *, company_id: uuid.UUID, example_id: uuid.UUID
) -> QueryExample:
    example = await repo.get_example(session, company_id=company_id, example_id=example_id)
    if example is None:
        raise NotFoundError()
    return example


async def rename_example(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    example_id: uuid.UUID,
    title: str,
) -> QueryExample:
    example = await get_example(session, company_id=company_id, example_id=example_id)
    _require_live(example)
    clean_title = title.strip()
    if await repo.example_title_taken(
        session, company_id=company_id, title=clean_title, exclude=example_id
    ):
        raise ConflictError("example_title_taken")
    example.title = clean_title
    await session.flush()
    audit.record(
        session,
        action="catalog.example.renamed",
        object_type="query_example",
        object_id=example.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"title": example.title},
    )
    return example


async def add_example_version(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    example_id: uuid.UUID,
    when_to_use: str,
    sql: str,
) -> QueryExampleVersion:
    """Новая версия примера: S5b показывает разницу со старой, старая цела."""
    example = await get_example(session, company_id=company_id, example_id=example_id)
    _require_live(example)
    clean_sql = sql.strip()
    if not clean_sql:
        raise ConflictError("sql_required")

    existing = await repo.list_example_versions(
        session, company_id=company_id, example_id=example_id
    )
    if existing and existing[0].sql == clean_sql and existing[0].when_to_use == when_to_use.strip():
        raise ConflictError("sql_unchanged")
    params = template.find_params(clean_sql)

    connection = await warehouse.get_connection(
        session, company_id=company_id, connection_id=example.connection_id
    )
    version = QueryExampleVersion(
        example_id=example.id,
        company_id=company_id,
        number=await repo.next_example_version_number(session, example_id=example.id),
        when_to_use=when_to_use.strip(),
        sql=clean_sql,
        dialect=connection.driver,
        tables=detected_tables(
            clean_sql,
            driver=Driver(connection.driver),
            default_schema=warehouse.default_schema_of(connection),
        ),
        params=list(params),
        created_by=actor_id,
    )
    session.add(version)
    await session.flush()
    audit.record(
        session,
        action="catalog.example.version_added",
        object_type="query_example_version",
        object_id=version.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"example_id": str(example.id), "number": version.number},
    )
    return version


async def get_example_version(
    session: AsyncSession, *, company_id: uuid.UUID, version_id: uuid.UUID
) -> QueryExampleVersion:
    version = await repo.get_example_version(session, company_id=company_id, version_id=version_id)
    if version is None:
        raise NotFoundError()
    return version


# --- предложения и архив (раздел 16, раздел 14 «удаление — мягкое») -------------------


async def accept(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    item: Metric | QueryExample,
) -> Metric | QueryExample:
    """Принять предложение продакта или ассистента: «предложен» → «активен».

    «Проверен» — про SQL версии, а не про саму запись: его ставит аналитик
    после проверки на данных (шаг 3).
    """
    if item.status != CatalogStatus.PROPOSED:
        raise ConflictError("catalog_not_proposed")
    item.status = CatalogStatus.ACTIVE
    await session.flush()
    audit.record(
        session,
        action="catalog.proposal.accepted",
        object_type=item.__tablename__,
        object_id=item.id,
        company_id=company_id,
        actor_id=actor_id,
        details={},
    )
    return item


async def archive(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    item: Metric | QueryExample,
) -> Metric | QueryExample:
    """Мягкое удаление: история и ссылки одобренных тестов остаются (раздел 14)."""
    if item.status == CatalogStatus.ARCHIVED:
        return item
    item.status = CatalogStatus.ARCHIVED
    item.archived_at = datetime.now(UTC)
    await session.flush()
    audit.record(
        session,
        action="catalog.archived",
        object_type=item.__tablename__,
        object_id=item.id,
        company_id=company_id,
        actor_id=actor_id,
        details={},
    )
    return item


async def decline(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    item: Metric | QueryExample,
    reason: str = "",
) -> Metric | QueryExample:
    """Отклонить предложение (S5: «Принять» / «Отклонить»).

    Отклонённое уходит в архив, а не удаляется: предложение ассистента из
    исправлений в тесте (M4) — след работы, и видеть его потом полезнее, чем
    получить то же предложение снова.
    """
    if item.status != CatalogStatus.PROPOSED:
        raise ConflictError("catalog_not_proposed")
    item.status = CatalogStatus.ARCHIVED
    item.archived_at = datetime.now(UTC)
    await session.flush()
    audit.record(
        session,
        action="catalog.proposal.declined",
        object_type=item.__tablename__,
        object_id=item.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"reason": reason[:500]},
    )
    return item


async def propose_example(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    title: str,
    connection_id: uuid.UUID,
    when_to_use: str,
    sql: str,
    origin: dict[str, Any] | None = None,
) -> tuple[QueryExample, QueryExampleVersion]:
    """Точка входа M4: «сохранить исправленный запрос в библиотеку».

    Зовут её этапы 5 и 7 — из исправлений аналитика в тесте. На этапе 3 звать
    нечему, поэтому здесь только сама точка и её API: запись приходит со
    статусом «предложен» и ждёт владельца или аналитика (раздел 16).

    `origin` — откуда пришло предложение: id теста, шага, запроса. Без него
    принимающий не поймёт, что именно исправляли.
    """
    return await create_example(
        session,
        company_id=company_id,
        actor_id=actor_id,
        title=title,
        connection_id=connection_id,
        when_to_use=when_to_use,
        sql=sql,
        proposed=True,
        origin=origin,
    )


@dataclass(frozen=True, slots=True)
class VersionDiff:
    """Разница двух версий примера. Схема API строится из неё, не наоборот."""

    version_id: uuid.UUID
    number: int
    compared_to: uuid.UUID | None
    compared_to_number: int | None
    sql_diff: list[str]
    when_to_use_diff: list[str]


def version_diff(versions: Sequence[QueryExampleVersion], *, version_id: uuid.UUID) -> VersionDiff:
    """Разница версии с предыдущей (S5b).

    Считает сервер, а не экран: разницу читают и люди, и журнал, и она должна
    быть одна и та же. Версии приходят от новой к старой.
    """
    ordered = sorted(versions, key=lambda version: version.number)
    current = next((version for version in ordered if version.id == version_id), None)
    if current is None:
        raise NotFoundError()
    previous = next(
        (version for version in reversed(ordered) if version.number < current.number), None
    )
    return VersionDiff(
        version_id=current.id,
        number=current.number,
        compared_to=previous.id if previous else None,
        compared_to_number=previous.number if previous else None,
        sql_diff=_diff_lines(previous.sql if previous else "", current.sql),
        when_to_use_diff=_diff_lines(previous.when_to_use if previous else "", current.when_to_use),
    )


def _diff_lines(before: str, after: str) -> list[str]:
    """Единый diff без заголовков файлов: показывать нечего, кроме строк."""
    if before == after:
        return []
    return [
        line
        for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=2)
        if not line.startswith(("---", "+++"))
    ]


# Сколько находок отдаём ассистенту: больше в контекст не помещается с пользой,
# а длинный список модель начинает перебирать вместо того, чтобы спросить.
SEARCH_LIMIT = 10


async def search_metrics(
    session: AsyncSession, *, company_id: uuid.UUID, query: str, limit: int = SEARCH_LIMIT
) -> list[tuple[Metric, MetricVersion | None]]:
    """Метрики по словам человека и последняя версия SQL каждой (`search_metrics`).

    Ищутся только живые метрики: предложенную выбрать главной нельзя, а
    архивная — ответ на вопрос, которого никто не задавал.
    """
    metrics = await repo.search_metrics(session, company_id=company_id, query=query, limit=limit)
    return [
        (metric, await latest_metric_version(session, company_id=company_id, metric_id=metric.id))
        for metric in metrics
    ]


async def search_examples(
    session: AsyncSession, *, company_id: uuid.UUID, query: str, limit: int = SEARCH_LIMIT
) -> list[tuple[QueryExample, QueryExampleVersion | None]]:
    """Примеры запросов компании: образец, по которому ассистент пишет SQL (раздел 8)."""
    examples = await repo.search_examples(session, company_id=company_id, query=query, limit=limit)
    return [
        (
            example,
            await latest_example_version(session, company_id=company_id, example_id=example.id),
        )
        for example in examples
    ]


async def latest_metric_version(
    session: AsyncSession, *, company_id: uuid.UUID, metric_id: uuid.UUID
) -> MetricVersion | None:
    versions = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    return versions[0] if versions else None


async def latest_example_version(
    session: AsyncSession, *, company_id: uuid.UUID, example_id: uuid.UUID
) -> QueryExampleVersion | None:
    versions = await repo.list_example_versions(
        session, company_id=company_id, example_id=example_id
    )
    return versions[0] if versions else None


async def latest_verified_metric_version(
    session: AsyncSession, *, company_id: uuid.UUID, metric_id: uuid.UUID
) -> MetricVersion | None:
    """Последняя подписанная аналитиком версия: анализ по плану считает только по ней (15.5)."""
    versions = await repo.list_metric_versions(session, company_id=company_id, metric_id=metric_id)
    return next((version for version in versions if version.verified_at is not None), None)
