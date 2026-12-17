"""Подсказка о колонках с персональными данными (S3, «Тест подключения»).

Это подсказка, а не запрет: решение исключить колонку принимает человек на
вкладке «Видимые таблицы». Правила — в коде, а не в промпте: модель этих
колонок всё равно не видит (ТЗ 9).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# Куски имён колонок, за которыми обычно стоят персональные данные.
PII_PARTS: tuple[str, ...] = (
    "email",
    "e_mail",
    "mail",
    "phone",
    "msisdn",
    "passport",
    "inn",
    "snils",
    "iban",
    "card_number",
    "pan",
    "cvv",
    "birth",
    "dob",
    "address",
    "street",
    "zip",
    "postcode",
    "lastname",
    "last_name",
    "firstname",
    "first_name",
    "middle_name",
    "fullname",
    "full_name",
    "ip_address",
    "device_id",
    "latitude",
    "longitude",
)

_PART = re.compile("|".join(re.escape(part) for part in PII_PARTS))


def looks_personal(column: str) -> bool:
    return _PART.search(column.lower()) is not None


def warn(table: str, columns: Iterable[str]) -> str:
    """Одна строка предупреждения на таблицу или пустая строка."""
    found = sorted({column for column in columns if looks_personal(column)})
    if not found:
        return ""
    return f"{table}: похоже на персональные данные — {', '.join(found)}"
