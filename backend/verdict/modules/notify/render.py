"""Шаблоны писем RU/EN (ТЗ A7, F6).

Тело — Jinja2 из `templates/<kind>.<locale>.(html|txt)`, тема — отсюда: строка в
одну фразу не стоит файла, а видеть все темы рядом удобно.

Текстовая часть обязательна: почтовые клиенты без HTML и Mailpit показывают её,
и по ней же тесты проверяют содержимое письма.
"""

from __future__ import annotations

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
        "ru": "{member_name} присоединился к Verdict",
        "en": "{member_name} joined Verdict",
    },
}

ROLE_NAMES: dict[Role, dict[str, str]] = {
    Role.OWNER: {"ru": "владелец", "en": "owner"},
    Role.ANALYST: {"ru": "аналитик", "en": "analyst"},
    Role.PRODUCT: {"ru": "продакт", "en": "product manager"},
}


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
        subject=subject,
        text=_env.get_template(f"{kind.value}.{locale}.txt").render(full),
        html=_env.get_template(f"{kind.value}.{locale}.html").render(full),
    )
