"""Файл-источник анализа (D1, этап 7, шаг 4): загрузка, колонки, сопоставление с планом.

Файл — те же строки «одна единица — одна строка», что отдаёт хранилище:
единица, вариант, сегменты и значения метрик. Сопоставление говорит, какая
колонка файла что значит, и после него анализ читает файл тем же кодом, что и
ответ хранилища (`frames`): так «хранилище = файл» сходится по построению.

В API — только запись потока и разбор заголовка: колонки и их типы по первой
тысяче строк. Весь файл читает воркер анализа.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import PurePath
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.files import storage
from verdict.modules.files.models import Dataset, FileFormat

register_messages(
    {
        "file_format_unsupported": {
            "ru": "Нужен файл CSV или Parquet.",
            "en": "Upload a CSV or Parquet file.",
        },
        "file_unreadable": {
            "ru": "Файл не читается: проверьте формат и содержимое.",
            "en": "The file cannot be read: check its format and content.",
        },
        "file_mapping_invalid": {
            "ru": "Сопоставление колонок не подходит к файлу или плану.",
            "en": "The column mapping does not fit the file or the plan.",
        },
    }
)

SAMPLE_ROWS = 1000
EXTENSIONS = {".csv": FileFormat.CSV, ".parquet": FileFormat.PARQUET, ".pq": FileFormat.PARQUET}


def format_of(filename: str) -> FileFormat:
    found = EXTENSIONS.get(PurePath(filename).suffix.lower())
    if found is None:
        raise ConflictError("file_format_unsupported")
    return found


async def upload(
    session: AsyncSession,
    *,
    settings: Settings,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    filename: str,
    chunks: AsyncIterator[bytes],
) -> Dataset:
    """Сохранить файл и описать его колонки. Право и статус теста проверил вызывающий."""
    file_format = format_of(filename)
    dataset_id = uuid.uuid4()
    key = f"{company_id}/{dataset_id}.{file_format.value}"
    size, newlines = await storage.save(settings, key, chunks)
    path = storage.path_of(settings, key)
    try:
        columns, rows = await asyncio.to_thread(_describe, path, file_format, newlines)
    except ConflictError:
        await storage.remove(settings, key)
        raise

    dataset = Dataset(
        id=dataset_id,
        company_id=company_id,
        test_id=test_id,
        # Имя — только для глаз: путь в хранилище строит код.
        filename=PurePath(filename).name[:255],
        file_format=file_format,
        size_bytes=size,
        storage_key=key,
        rows=rows,
        columns=columns,
        created_by=actor_id,
    )
    session.add(dataset)
    await session.flush()
    audit.record(
        session,
        action="files.dataset.uploaded",
        object_type="dataset",
        object_id=dataset.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"test_id": str(test_id), "size_bytes": size, "rows": rows},
    )
    return dataset


def _describe(
    path: Any, file_format: FileFormat, newlines: int
) -> tuple[list[dict[str, Any]], int]:
    """Имена и типы колонок — без значений; строк — по метаданным или переводам строки."""
    try:
        if file_format is FileFormat.PARQUET:
            meta = pq.ParquetFile(path)
            sample = (
                meta.read_row_group(0).slice(0, SAMPLE_ROWS).to_pandas()
                if meta.num_row_groups
                else pd.DataFrame(columns=meta.schema_arrow.names)
            )
            rows = meta.metadata.num_rows
        else:
            sample = pd.read_csv(path, nrows=SAMPLE_ROWS)
            # Заголовок — одна строка; у последней записи перевода строки может не быть.
            rows = max(newlines - 1, 0)
            if rows == 0 and len(sample):
                rows = len(sample)
    except (ValueError, OSError, pd.errors.ParserError) as error:
        raise ConflictError(
            "file_unreadable", {"format": file_format.value, "reason": str(error)[:200]}
        ) from error
    columns = [{"name": str(name), "dtype": _kind(sample[name])} for name in sample.columns]
    return columns, int(rows)


def _kind(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "boolean"
    if pd.api.types.is_numeric_dtype(series):
        return "number"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"
    return "text"


async def get(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, dataset_id: uuid.UUID
) -> Dataset:
    dataset = await session.scalar(
        select(Dataset).where(
            Dataset.id == dataset_id,
            Dataset.company_id == company_id,
            Dataset.test_id == test_id,
        )
    )
    if dataset is None:
        raise NotFoundError()
    return dataset


async def list_for_test(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[Dataset]:
    stmt = (
        select(Dataset)
        .where(Dataset.company_id == company_id, Dataset.test_id == test_id)
        .order_by(Dataset.created_at.desc())
    )
    return list((await session.scalars(stmt)).all())


def mapping_problems(
    dataset: Dataset,
    column_map: dict[str, Any],
    *,
    metrics: list[dict[str, Any]],
    segments: list[str],
) -> list[str]:
    """Что не так с сопоставлением: колонки нет в файле, роль не указана.

    `metrics` — метрики плана сравнений (`analysis/comparisons.py`); главная
    обязательна, без остальных анализ идёт с пометкой. Сегменты плана тоже
    необязательны: не сопоставленный сегмент — отклонение, а не отказ.
    """
    present = {column["name"] for column in dataset.columns}
    problems: list[str] = []

    def need(role: str, column: Any) -> None:
        if not column:
            problems.append(f"{role}: missing")
        elif column not in present:
            problems.append(f"{role}: no column {column}")

    need("unit_id", column_map.get("unit_id"))
    need("variant", column_map.get("variant"))
    # День необязателен (ADR-0006): без него нет только динамики в отчёте.
    if column_map.get("day"):
        need("day", column_map["day"])
    for name, column in (column_map.get("segments") or {}).items():
        if name not in segments:
            problems.append(f"segment {name}: not in plan")
        else:
            need(f"segment {name}", column)

    mapped = column_map.get("metrics") or {}
    for metric in metrics:
        columns = mapped.get(metric["metric_id"])
        if columns is None:
            if metric["role"] == "primary":
                problems.append("primary metric: missing")
            continue
        roles = ("numerator", "denominator") if metric["metric_type"] == "ratio" else ("value",)
        for role in roles:
            need(f"metric {metric['metric_id']} {role}", columns.get(role))
    known = {metric["metric_id"] for metric in metrics}
    problems += [f"metric {name}: not in plan" for name in mapped if name not in known]
    return problems


async def set_mapping(
    session: AsyncSession,
    *,
    dataset: Dataset,
    actor_id: uuid.UUID | None,
    column_map: dict[str, Any],
    metrics: list[dict[str, Any]],
    segments: list[str],
) -> Dataset:
    problems = mapping_problems(dataset, column_map, metrics=metrics, segments=segments)
    if problems:
        raise ConflictError("file_mapping_invalid", {"problems": problems[:10]})
    dataset.column_map = column_map
    await session.flush()
    audit.record(
        session,
        action="files.dataset.mapped",
        object_type="dataset",
        object_id=dataset.id,
        company_id=dataset.company_id,
        actor_id=actor_id,
        details={"roles": sorted(column_map)},
    )
    return dataset
