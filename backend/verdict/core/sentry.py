"""Sentry (F4). Включается только наличием SENTRY_DSN.

У клиента ошибки уходят наружу лишь с его согласия (tech-spec 14.3), поэтому
пустой DSN — рабочее состояние, а не поломка. Перед отправкой из события
вычищается всё, по чему можно опознать человека или чем можно воспользоваться:
почты, токены, ключи, тела запросов, переменные кадров стека. Логика очистки
перенесена из verdict_backend/observability.py.
"""

from __future__ import annotations

import re
from typing import Any

from verdict.config import Settings

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Ссылки приглашения и сброса несут токен параметром — он попадает в текст
# исключения вместе с URL, до любой очистки query_string.
_SECRET_RE = re.compile(r"(?i)\b(token|password|passwd|secret|api[_-]?key)\s*[=:]\s*\S+")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[\w.\-]+")
_APIKEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
_SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "x-csrf-token"})


def scrub(text: str) -> str:
    text = _EMAIL_RE.sub("<email>", text)
    text = _BEARER_RE.sub("Bearer <removed>", text)
    text = _APIKEY_RE.sub("<key>", text)
    return _SECRET_RE.sub(lambda m: f"{m.group(1)}=<removed>", text)


def scrub_event(event: dict[str, Any], _hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Править событие, а не выбрасывать: знать о падении нужно, знать почту — нет."""
    request = event.get("request")
    if isinstance(request, dict):
        headers = request.get("headers")
        if isinstance(headers, dict):
            for name in list(headers):
                if name.lower() in _SENSITIVE_HEADERS:
                    headers[name] = "<removed>"
        request.pop("query_string", None)
        request.pop("data", None)
        request.pop("cookies", None)

    if isinstance(event.get("message"), str):
        event["message"] = scrub(event["message"])
    logentry = event.get("logentry")
    if isinstance(logentry, dict) and isinstance(logentry.get("message"), str):
        logentry["message"] = scrub(logentry["message"])

    for entry in (event.get("exception") or {}).get("values") or []:
        if isinstance(entry.get("value"), str):
            entry["value"] = scrub(entry["value"])
        for frame in (entry.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        if isinstance(crumb.get("message"), str):
            crumb["message"] = scrub(crumb["message"])

    extra = event.get("extra")
    if isinstance(extra, dict):
        for key, value in list(extra.items()):
            if isinstance(value, str):
                extra[key] = scrub(value)

    event.pop("user", None)
    return event


def init_sentry(settings: Settings, component: str) -> bool:
    """Поднять Sentry, если задан DSN. `component` разделяет api и worker."""
    dsn = settings.sentry_dsn.get_secret_value()
    if not dsn:
        return False

    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        environment=settings.app_env.value,
        traces_sample_rate=0.0,
        # Сбор данных интеграциями выключен целиком; scrub_event — вторая линия.
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": ["user-agent"]}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "gen_ai": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "stack_frame_variables": False,
        },
        max_request_body_size="never",
        before_send=scrub_event,  # type: ignore[arg-type]
    )
    sentry_sdk.set_tag("component", component)
    return True
