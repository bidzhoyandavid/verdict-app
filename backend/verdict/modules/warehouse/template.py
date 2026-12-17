"""Шаблон SQL: параметры периода и теста подставляет код (этап 3, шаг 2).

Эталонный SQL метрики и пример запроса пишутся не под конкретный тест, а под
любой: границы периода и идентификатор эксперимента в тексте стоят
местозаполнителями `{start}`, `{end}`, `{experiment}`, `{exposure}`.

Два правила, из которых следует всё остальное:

1. **Значения уходят в хранилище параметрами драйвера, а не склейкой строк.**
   Склейка — это SQL-инъекция через поле формы «идентификатор теста», и
   `sqlguard` её не поймает: он разбирает текст уже после склейки и видит
   законный запрос.
2. **Неизвестный параметр — отказ до обращения к базе.** `{customer_id}` в
   шаблоне означает, что автор ждёт подстановки, которой не будет; выполнить
   такой запрос молча — отдать в хранилище фигурную скобку как литерал.

`{exposure}` стоит особняком: это имя таблицы назначений, а имя таблицы
параметром драйвера не передаётся ни в одной из трёх СУБД. Оно подставляется в
текст, поэтому проверяется как идентификатор (схема и имя из букв, цифр и
подчёркиваний), а дальше его всё равно встречает `sqlguard` со списком видимых
таблиц: подставить чужую таблицу не выйдет.

Отсюда два текста одного запроса (`Rendered`): `sql` с местозаполнителями
драйвера уходит в хранилище вместе со значениями, `sql_for_guard` с
литералами — в `sqlguard` и `EXPLAIN`. Разбор у них одинаковый: таблицы,
колонки и функции от способа передачи значения не зависят, а sqlglot разбирает
литерал в любом диалекте — чего нельзя сказать про `%(start)s`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from verdict.core.errors import AppError, register_messages
from verdict.modules.warehouse.models import Driver

register_messages(
    {
        "template_unknown_param": {
            "ru": "В запросе неизвестный параметр: допустимы {start}, {end}, {experiment}, "
            "{exposure}.",
            "en": "Unknown parameter in the query: only {start}, {end}, {experiment} and "
            "{exposure} are allowed.",
        },
        "template_value_missing": {
            "ru": "Для параметра запроса не передано значение.",
            "en": "No value was given for a query parameter.",
        },
        "template_bad_identifier": {
            "ru": "Имя таблицы назначений недопустимо.",
            "en": "The exposure table name is not valid.",
        },
        "template_bad_value": {
            "ru": "Значение параметра запроса недопустимо.",
            "en": "The value of a query parameter is not valid.",
        },
    }
)


class TemplateError(AppError):
    status_code = 422


class ParamKind(StrEnum):
    """Чем параметр становится в запросе.

    `VALUE` уходит параметром драйвера, `IDENTIFIER` подставляется в текст:
    имя таблицы связать параметром нельзя.
    """

    VALUE = "value"
    IDENTIFIER = "identifier"


@dataclass(frozen=True, slots=True)
class Param:
    name: str
    kind: ParamKind
    # Тип для ClickHouse: его местозаполнители типизированные ({start:Date}).
    clickhouse_type: str = ""


PARAMS: dict[str, Param] = {
    # Границы периода: включительно слева, исключительно справа — так считает
    # `abex`, и так нет спора про последний день.
    "start": Param("start", ParamKind.VALUE, "DateTime"),
    "end": Param("end", ParamKind.VALUE, "DateTime"),
    # Идентификатор теста в таблице назначений компании.
    "experiment": Param("experiment", ParamKind.VALUE, "String"),
    # Таблица назначений: подставляется в текст как идентификатор.
    "exposure": Param("exposure", ParamKind.IDENTIFIER),
}

# `{name}` — только наш местозаполнитель. Фигурные скобки ClickHouse
# (`{param:Type}`) под это не попадают: там есть двоеточие.
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# Идентификатор: `schema.table` или `table`, только буквы, цифры и подчёркивание.
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")

# Сколько символов разрешено значению-строке: идентификатор теста — не текст.
MAX_VALUE_LENGTH = 200


@dataclass(frozen=True, slots=True)
class Rendered:
    """Один запрос в двух видах: для хранилища и для разбора."""

    sql: str
    params: dict[str, Any] = field(default_factory=dict)
    sql_for_guard: str = ""
    used: tuple[str, ...] = ()


def find_params(sql: str) -> tuple[str, ...]:
    """Параметры шаблона в порядке появления. Неизвестный — отказ.

    Зовётся при сохранении версии: автор узнаёт про опечатку в `{strat}`
    сразу, а не при первой проверке на данных.
    """
    used: list[str] = []
    for match in PLACEHOLDER.finditer(sql):
        name = match.group(1)
        if name not in PARAMS:
            raise TemplateError("template_unknown_param", {"param": name})
        if name not in used:
            used.append(name)
    return tuple(used)


def render(
    sql: str, *, driver: Driver, values: Mapping[str, Any], default_schema: str = ""
) -> Rendered:
    """Подставить параметры: значения — драйверу, таблицу — в текст.

    `default_schema` дописывается таблице назначений без схемы, чтобы
    `sqlguard` сравнивал её с видимыми так же, как остальные таблицы запроса.
    """
    used = find_params(sql)
    missing = [name for name in used if values.get(name) is None]
    if missing:
        raise TemplateError("template_value_missing", {"params": missing})

    executable = sql
    for_guard = sql
    params: dict[str, Any] = {}
    for name in used:
        param = PARAMS[name]
        if param.kind is ParamKind.IDENTIFIER:
            identifier = _identifier(values[name], driver=driver, default_schema=default_schema)
            executable = executable.replace(f"{{{name}}}", identifier)
            for_guard = for_guard.replace(f"{{{name}}}", identifier)
            continue
        value = _value(values[name])
        params[name] = value
        executable = executable.replace(f"{{{name}}}", _placeholder(param, driver=driver))
        for_guard = for_guard.replace(f"{{{name}}}", _literal(value))

    return Rendered(sql=executable, params=params, sql_for_guard=for_guard, used=used)


def _placeholder(param: Param, *, driver: Driver) -> str:
    """Местозаполнитель драйвера: у каждой СУБД свой синтаксис."""
    match driver:
        case Driver.POSTGRES:
            return f"%({param.name})s"
        case Driver.CLICKHOUSE:
            return f"{{{param.name}:{param.clickhouse_type}}}"
        case Driver.BIGQUERY:
            return f"@{param.name}"


def _value(value: Any) -> Any:
    """Привести значение к тому, что драйвер умеет связать.

    Разрешены дата, время и короткая строка. Ничего другого в параметрах
    метрики не бывает, а список, словарь или объект драйвер развернёт в текст
    запроса — то есть вернёт ту самую склейку, от которой уходим.
    """
    if isinstance(value, datetime | date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text or len(text) > MAX_VALUE_LENGTH:
            raise TemplateError("template_bad_value", {"length": len(text)})
        return text
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TemplateError("template_bad_value", {"type": type(value).__name__})
    return value


def _identifier(value: Any, *, driver: Driver, default_schema: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.match(value.strip()):
        raise TemplateError("template_bad_identifier", {"value": str(value)[:100]})
    name = value.strip()
    if "." not in name and default_schema:
        name = f"{default_schema}.{name}"
    if driver is Driver.BIGQUERY:
        # BigQuery пишет полное имя в обратных кавычках целиком, а не по частям.
        return f"`{name}`"
    return ".".join(f'"{part}"' for part in name.split("."))


def _literal(value: Any) -> str:
    """Литерал для разбора и оценки. В хранилище уходит не он, а параметр."""
    if isinstance(value, datetime):
        return f"'{value.isoformat(sep=' ', timespec='seconds')}'"
    if isinstance(value, date):
        return f"'{value.isoformat()}'"
    if isinstance(value, str):
        # Кавычка внутри значения сюда не попадает: `_value` уже проверил
        # строку, а удваивание нужно, чтобы литерал остался одним токеном.
        return "'" + value.replace("'", "''") + "'"
    return str(value)


def encode(params: Mapping[str, Any]) -> dict[str, str]:
    """Значения в вид, который переживёт JSONB журнала.

    Дата и время становятся строкой ISO: воркер читает их из `query_run` и
    связывает заново, а не получает от api объекты в задаче.
    """
    return {
        name: value.isoformat() if isinstance(value, datetime | date) else str(value)
        for name, value in params.items()
    }


def decode(params: Mapping[str, Any]) -> dict[str, Any]:
    """Обратно в питоновские типы — по имени параметра, а не по виду строки.

    Набор параметров закрыт (`PARAMS`), поэтому гадать не нужно: `{start}` и
    `{end}` — всегда время, `{experiment}` — всегда строка. Драйверу важно
    получить именно время: строка сравнится с колонкой-меткой не везде.
    """
    decoded: dict[str, Any] = {}
    for name, value in params.items():
        param = PARAMS.get(name)
        if param is None:
            raise TemplateError("template_unknown_param", {"param": name})
        if param.clickhouse_type in {"Date", "DateTime"} and isinstance(value, str):
            try:
                decoded[name] = datetime.fromisoformat(value)
            except ValueError as error:
                raise TemplateError("template_bad_value", {"param": name}) from error
            continue
        decoded[name] = value
    return decoded
