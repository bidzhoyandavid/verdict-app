"""Шаблоны писем RU/EN (ТЗ A7, F6).

Тело — Jinja2 из `templates/<kind>.<locale>.(html|txt)`, тема — отсюда: строка в
одну фразу не стоит файла, а видеть все темы рядом удобно.

Текстовая часть обязательна: почтовые клиенты без HTML и Mailpit показывают её,
и по ней же тесты проверяют содержимое письма.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from verdict.modules.notify.mailer import Letter
from verdict.modules.notify.models import NotificationKind
from verdict.modules.org.models import Locale, Role

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

# StrictUndefined: забытая переменная — ошибка при отправке, а не дыра в письме.
_env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=select_autoescape(("html",)),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)

SUBJECTS: dict[NotificationKind, dict[str, str]] = {
    NotificationKind.INVITE: {
        "ru": "Приглашение в Verdict: {company_name}",
        "en": "Invitation to Verdict: {company_name}",
    },
    NotificationKind.PASSWORD_RESET: {
        "ru": "Сброс пароля в Verdict",
        "en": "Reset your Verdict password",
    },
    NotificationKind.MEMBER_JOINED: {
        "ru": "Новый участник в Verdict: {member_name}",
        "en": "{member_name} joined Verdict",
    },
    NotificationKind.DESIGN_REVIEW_REQUESTED: {
        "ru": "Нужна проверка дизайна: {test_name}",
        "en": "Design review needed: {test_name}",
    },
    NotificationKind.DESIGN_REVIEW_TAKEN: {
        "ru": "Дизайн на проверке: {test_name}",
        "en": "Design review started: {test_name}",
    },
    NotificationKind.DESIGN_REVIEW_OVERDUE: {
        "ru": "Проверку никто не взял: {test_name}",
        "en": "Review still not taken: {test_name}",
    },
    NotificationKind.DESIGN_RETURNED: {
        "ru": "Дизайн возвращён: {test_name}",
        "en": "Design returned: {test_name}",
    },
    NotificationKind.DESIGN_APPROVED: {
        "ru": "Дизайн одобрен: {test_name}",
        "en": "Design approved: {test_name}",
    },
    NotificationKind.DESIGN_PLAN_CHANGED: {
        "ru": "План теста изменён: {test_name}",
        "en": "Test plan changed: {test_name}",
    },
    NotificationKind.PLAN_CHANGE_REQUESTED: {
        "ru": "Просят изменить план: {test_name}",
        "en": "Plan change requested: {test_name}",
    },
    NotificationKind.PLAN_CHANGE_APPROVED: {
        "ru": "Новый план действует: {test_name}",
        "en": "New plan in force: {test_name}",
    },
    NotificationKind.PLAN_CHANGE_RETURNED: {
        "ru": "Изменение плана отклонено: {test_name}",
        "en": "Plan change refused: {test_name}",
    },
    NotificationKind.PLAN_CHANGE_OVERDUE: {
        "ru": "Тест ждёт решения: {test_name}",
        "en": "The test is waiting for a decision: {test_name}",
    },
    NotificationKind.ANALYSIS_DUE: {
        "ru": "Пора анализировать: {test_name}",
        "en": "Time to analyze: {test_name}",
    },
    NotificationKind.STOPPED_EARLY: {
        "ru": "Тест остановлен досрочно: {test_name}",
        "en": "Test stopped early: {test_name}",
    },
    NotificationKind.DEV_TASK_EDITED: {
        "ru": "Задачу на разработку изменили: {test_name}",
        "en": "Development task changed: {test_name}",
    },
    NotificationKind.ANALYSIS_CONFIRMATION_NEEDED: {
        "ru": "Анализ ждёт подтверждения: {test_name}",
        "en": "Analysis awaits your confirmation: {test_name}",
    },
    NotificationKind.CONCLUSION_REVIEW_NEEDED: {
        "ru": "Нужна проверка вывода: {test_name}",
        "en": "Conclusion needs review: {test_name}",
    },
    NotificationKind.CONCLUSION_RETURNED: {
        "ru": "Вывод возвращён с вопросом: {test_name}",
        "en": "Conclusion returned with a question: {test_name}",
    },
    NotificationKind.CONCLUSION_APPROVED: {
        "ru": "Вывод одобрен, пора решать: {test_name}",
        "en": "Conclusion approved, time to decide: {test_name}",
    },
    NotificationKind.TEST_DECIDED: {
        "ru": "Решение по тесту принято: {test_name}",
        "en": "Decision made on the test: {test_name}",
    },
    NotificationKind.METRIC_CHECK_NEEDED: {
        "ru": "Метрике нужна проверка: {metric_name}",
        "en": "Metric needs a check: {metric_name}",
    },
}

STOP_REASONS: dict[str, dict[str, str]] = {
    "harm": {"ru": "сбой или вред", "en": "a failure or harm"},
    "not_needed": {"ru": "тест не нужен", "en": "the test is not needed"},
    "already_visible": {"ru": "«уже видно»", "en": '"already visible"'},
}

ROLE_NAMES: dict[Role, dict[str, str]] = {
    Role.OWNER: {"ru": "владелец", "en": "owner"},
    Role.ANALYST: {"ru": "аналитик", "en": "analyst"},
    Role.PRODUCT: {"ru": "продакт", "en": "product manager"},
}


# Поля формы, плана и предрасчёта словами. Полноту проверяет тест: новое поле
# плана без названия здесь пришло бы в письме служебным именем.
FIELD_NAMES: dict[str, dict[str, str]] = {
    "name": {"ru": "Название", "en": "Name"},
    "change": {"ru": "Что меняем", "en": "Change"},
    "hypothesis": {"ru": "Гипотеза", "en": "Hypothesis"},
    "platform": {"ru": "Платформа", "en": "Platform"},
    "planned_start": {"ru": "Желаемая дата запуска", "en": "Planned start"},
    "primary_metric_id": {"ru": "Главная метрика", "en": "Primary metric"},
    "secondary_metric_ids": {"ru": "Дополнительные метрики", "en": "Secondary metrics"},
    "guardrail_metric_ids": {"ru": "Метрики-ограничители", "en": "Guardrail metrics"},
    "randomization_unit": {"ru": "Единица рандомизации", "en": "Randomization unit"},
    "variants": {"ru": "Число вариантов", "en": "Variants"},
    "shares": {"ru": "Доли вариантов", "en": "Variant shares"},
    "audience": {"ru": "Аудитория", "en": "Audience"},
    "exclusions": {"ru": "Исключения", "en": "Exclusions"},
    "guardrails": {"ru": "Ограничители", "en": "Guardrails"},
    "decision_rule": {"ru": "Критерий решения", "en": "Decision rule"},
    "method": {"ru": "Метод анализа", "en": "Analysis method"},
    "variance_reduction": {"ru": "Снижение дисперсии", "en": "Variance reduction"},
    "assignment_table": {"ru": "Таблица назначений", "en": "Assignment table"},
    "assignment_unit_column": {"ru": "Колонка единицы", "en": "Unit column"},
    "assignment_variant_column": {"ru": "Колонка варианта", "en": "Variant column"},
    "assignment_experiment_column": {"ru": "Колонка теста", "en": "Experiment column"},
    "experiment_key": {"ru": "Ключ теста", "en": "Experiment key"},
    "assignment_time_column": {"ru": "Колонка времени назначения", "en": "Assignment time column"},
    "control_variant": {"ru": "Контрольная группа", "en": "Control group"},
    "segment_columns": {"ru": "Колонки сегментов", "en": "Segment columns"},
    "baseline_value": {"ru": "Базовое значение", "en": "Baseline value"},
    "baseline_std": {"ru": "Разброс базового значения", "en": "Baseline spread"},
    "units_per_day": {"ru": "Единиц в день", "en": "Units per day"},
    "expected_effect": {"ru": "Ожидаемый эффект", "en": "Expected effect"},
    "duration_days": {"ru": "Срок, дней", "en": "Duration, days"},
    "notes": {"ru": "Заметки", "en": "Notes"},
    # Разделы задачи на разработку (S16).
    "logging": {"ru": "Логирование", "en": "Logging"},
    "acceptance": {"ru": "Критерии готовности", "en": "Acceptance criteria"},
    "sample_total": {"ru": "Выборка всего", "en": "Sample total"},
    "days": {"ru": "Срок, дней", "en": "Days"},
    "metric_version_id": {"ru": "SQL главной метрики", "en": "Primary metric SQL"},
    "baseline_run_id": {"ru": "Запрос базовых значений", "en": "Baseline query"},
}
UNIT_NAMES: dict[str, dict[str, str]] = {
    "user": {"ru": "Пользователь", "en": "User"},
    "session": {"ru": "Сессия", "en": "Session"},
    "device": {"ru": "Устройство", "en": "Device"},
    "account": {"ru": "Аккаунт", "en": "Account"},
    "other": {"ru": "Другое", "en": "Other"},
}
# Из предрасчёта в письмо идёт то, ради чего его открывают: сколько людей и
# сколько ждать. Остальные числа — на экране.
LETTER_ESTIMATE_FIELDS = frozenset({"sample_total", "days"})
MAX_VALUE_LENGTH = 200


def field_name(name: str, locale: str) -> str:
    return FIELD_NAMES.get(name, {}).get(locale, name)


def describe_changes(changes: list[dict[str, Any]], locale: str) -> list[dict[str, str | None]]:
    """Правка плана строками письма: название, было, стало.

    У ссылок (метрики, версии SQL) значений нет: идентификатор человеку ничего
    не скажет, достаточно того, что поле сменилось.
    """
    lines: list[dict[str, str | None]] = []
    for change in changes:
        name = str(change["field"])
        if change["group"] == "estimate" and name not in LETTER_ESTIMATE_FIELDS:
            continue
        is_link = name.endswith(("_id", "_ids"))
        lines.append(
            {
                "name": field_name(name, locale),
                "before": None if is_link else _value(name, change["before"], locale),
                "after": None if is_link else _value(name, change["after"], locale),
            }
        )
    return lines


def _value(name: str, value: Any, locale: str) -> str:
    if value is None or value == "" or value == []:
        return "—"
    if name == "randomization_unit":
        return UNIT_NAMES.get(str(value), {}).get(locale, str(value))
    if isinstance(value, float):
        return f"{value:.6g}" if abs(value) < 1e6 else f"{value:.0f}"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    text = str(value)
    return text if len(text) <= MAX_VALUE_LENGTH else text[: MAX_VALUE_LENGTH - 1] + "…"


def day(value: str | None, locale: str) -> str | None:
    """Дата письма словами языка. Время в письмах не пишем: сутки — по поясу компании."""
    if not value:
        return None
    return date.fromisoformat(value).strftime("%d.%m.%Y" if locale == "ru" else "%d %b %Y")


def stop_reason(reason: str, locale: str) -> str:
    return STOP_REASONS.get(reason, {}).get(locale, reason)


def role_name(role: str, locale: str) -> str:
    names = ROLE_NAMES.get(Role(role), {})
    return names.get(locale) or names.get("en") or role


def normalize_locale(locale: str) -> str:
    return locale if locale in tuple(Locale) else Locale.RU.value


def render(
    kind: NotificationKind, locale: str, context: dict[str, Any], *, to_email: str, to_name: str
) -> Letter:
    locale = normalize_locale(locale)
    full = {**context, "locale": locale}
    subject = SUBJECTS[kind][locale].format(**{k: v for k, v in full.items() if v is not None})
    return Letter(
        to_email=to_email,
        to_name=to_name,
        # Название теста пишет человек, а перевод строки в теме — это чужой
        # заголовок письма: почтовая библиотека на нём падает.
        subject=" ".join(subject.split()),
        text=_env.get_template(f"{kind.value}.{locale}.txt").render(full),
        html=_env.get_template(f"{kind.value}.{locale}.html").render(full),
    )
