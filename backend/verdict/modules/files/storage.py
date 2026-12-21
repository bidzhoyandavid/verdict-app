"""Хранилище файлов: где лежат загруженные источники анализа (tech-spec, `FILES_BACKEND`).

В MVP — локальный каталог (`FILES_DIR`, том контейнера). S3-совместимое
хранилище объявлено в настройках, но не подключено: включим по первому
клиенту, которому оно нужно, с проверкой на настоящем MinIO, а не наугад.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from verdict.config import Settings
from verdict.core.errors import ConflictError, register_messages

register_messages(
    {
        "files_backend_unsupported": {
            "ru": "Хранилище файлов S3 пока не подключено: используйте локальный каталог.",
            "en": "The S3 file store is not available yet: use the local directory.",
        },
        "file_too_large": {
            "ru": "Файл больше допустимого размера.",
            "en": "The file is larger than allowed.",
        },
    }
)

CHUNK = 1024 * 1024


def _root(settings: Settings) -> Path:
    if settings.files_backend != "local":
        raise ConflictError("files_backend_unsupported")
    return Path(settings.files_dir)


def path_of(settings: Settings, key: str) -> Path:
    """Путь файла по ключу. Ключ строит код (`company/uuid.ext`), а не имя от человека."""
    root = _root(settings).resolve()
    path = (root / key).resolve()
    # Ключ не из запроса, но выход за каталог всё равно отказ, а не файл соседа.
    if root not in path.parents:
        raise ConflictError("files_backend_unsupported")
    return path


async def save(settings: Settings, key: str, chunks: AsyncIterator[bytes]) -> tuple[int, int]:
    """Записать поток в файл. Возвращает размер и число переводов строки.

    Строки считаются на лету: для CSV это число записей без второго прохода по
    файлу в API. Больше лимита — запись обрывается, а файл удаляется.
    """
    path = path_of(settings, key)
    limit = settings.files_max_mb * 1024 * 1024
    size = newlines = 0
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    handle = await asyncio.to_thread(path.open, "wb")
    try:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise ConflictError("file_too_large", {"limit_mb": settings.files_max_mb})
            newlines += chunk.count(b"\n")
            await asyncio.to_thread(handle.write, chunk)
    except BaseException:
        handle.close()
        await asyncio.to_thread(path.unlink, missing_ok=True)
        raise
    handle.close()
    return size, newlines


async def remove(settings: Settings, key: str) -> None:
    await asyncio.to_thread(path_of(settings, key).unlink, missing_ok=True)
