"""Данные анализа в одном виде — из хранилища и из файла (этап 7, шаг 4).

Таблица на метрику: строка на единицу, колонки `unit_id`, `variant`,
`variants_seen`, `segment_0…` и значение метрики (`value` или `numerator` и
`denominator`). Хранилище отдаёт её запросом `query.build`; файл приводится к
ней по сопоставлению колонок. Дальше конвейер не знает, откуда пришли строки.

Таблицы живут только в памяти воркера: ни в базу, ни в модель они не идут.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from verdict.modules.analysis import query
from verdict.modules.files.models import FileFormat
from verdict.modules.warehouse.adapters import QueryResult


def from_result(result: QueryResult) -> pd.DataFrame:
    """Ответ хранилища — как есть: колонки уже названы сборщиком запроса."""
    return pd.DataFrame.from_records(
        list(result.rows), columns=[str(name).lower() for name in result.columns]
    )


def from_file(
    path: Path,
    *,
    file_format: FileFormat | str,
    column_map: dict[str, Any],
    metrics: list[dict[str, Any]],
    segments: list[str],
) -> dict[str, pd.DataFrame]:
    """Файл → таблица на каждую сопоставленную метрику, в том же виде, что из хранилища.

    Единица, встреченная в файле несколько раз, сворачивается так же, как
    назначения в хранилище: вариант — наименьший, `variants_seen` — сколько
    разных; значения метрики суммируются — как события одной единицы.
    """
    unit, variant = column_map["unit_id"], column_map["variant"]
    mapped_segments = column_map.get("segments") or {}
    mapped_metrics = column_map.get("metrics") or {}
    wanted = {unit, variant, *mapped_segments.values()}
    for columns in mapped_metrics.values():
        wanted.update(columns.values())

    if FileFormat(file_format) is FileFormat.PARQUET:
        raw = pd.read_parquet(path, columns=sorted(wanted))
    else:
        raw = pd.read_csv(path, usecols=sorted(wanted))

    grouped = raw.groupby(unit, sort=True, dropna=True)
    base = pd.DataFrame(
        {
            query.UNIT: grouped[variant].min().index,
            query.VARIANT: grouped[variant].min().to_numpy(),
            query.SEEN: grouped[variant].nunique().to_numpy(),
        }
    )
    for index, name in enumerate(segments):
        column = mapped_segments.get(name)
        if column is not None:
            base[query.segment_column(index)] = grouped[column].min().to_numpy()

    frames: dict[str, pd.DataFrame] = {}
    for metric in metrics:
        columns = mapped_metrics.get(metric["metric_id"])
        if columns is None:
            continue
        frame = base.copy()
        for role in query.metric_columns(metric["metric_type"]):
            # min_count=1: единица без значения остаётся пустой, а не нулём —
            # что считать нулём, решает конвейер, как и для хранилища.
            frame[role] = grouped[columns[role]].sum(min_count=1).to_numpy()
        frames[metric["metric_id"]] = frame
    return frames
