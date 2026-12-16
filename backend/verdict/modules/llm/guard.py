"""Проверка «строки данных не уходят в модель» (ТЗ 9, tech-spec 15.1).

Правило держит код инструментов: модели отдаются схемы, SQL и агрегаты. Эта
проверка — сторож в тестах: фиктивный провайдер получает значения из строк
демо-данных и их идентификаторы и падает, если любое встретилось в запросе.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from verdict.modules.llm.schemas import LLMRequest

# Короче — ложные срабатывания: «12» найдётся в любом «2012».
MIN_FORBIDDEN_LENGTH = 4


class DataLeakError(AssertionError):
    """В запрос к модели попали данные, которым там не место. Только для тестов."""


def normalize_forbidden(values: Iterable[object]) -> frozenset[str]:
    result = frozenset(str(value) for value in values)
    short = sorted(value for value in result if len(value) < MIN_FORBIDDEN_LENGTH)
    if short:
        raise ValueError(
            f"forbidden values shorter than {MIN_FORBIDDEN_LENGTH} chars match by accident: {short}"
        )
    return result


def _strings(node: Any) -> Iterator[str]:
    # Обход всех полей, а не поиск в JSON целиком: экранирование кавычек и
    # юникода в JSON спрятало бы значение от поиска подстроки.
    if isinstance(node, str):
        yield node
    elif isinstance(node, bool) or node is None:
        return
    elif isinstance(node, int | float):
        yield str(node)
    elif isinstance(node, dict):
        for key, value in node.items():
            yield str(key)
            yield from _strings(value)
    elif isinstance(node, list | tuple):
        for item in node:
            yield from _strings(item)


def find_leaks(request: LLMRequest, forbidden: frozenset[str]) -> list[str]:
    """Запрещённые значения, найденные в запросе, — по порядку и без повторов."""
    if not forbidden:
        return []
    found: list[str] = []
    for text in _strings(request.model_dump()):
        for value in forbidden:
            if value in text and value not in found:
                found.append(value)
    return found


def assert_no_leaks(request: LLMRequest, forbidden: frozenset[str]) -> None:
    leaks = find_leaks(request, forbidden)
    if leaks:
        raise DataLeakError(f"data sent to the model: {leaks}")
