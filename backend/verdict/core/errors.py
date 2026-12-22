"""Единый формат ошибок API: {code, message, details} (tech-spec 8).

`code` — стабильный ключ для фронта и тестов; `message` — текст на языке
пользователя. Фронт показывает `message`, а ветвится по `code`.
"""

from __future__ import annotations

from typing import Annotated, Any, cast

import structlog
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from verdict.config import get_settings

log = structlog.get_logger(__name__)

MESSAGES: dict[str, dict[str, str]] = {
    "validation_error": {
        "ru": "Проверьте введённые данные.",
        "en": "Please check the submitted data.",
    },
    "not_found": {"ru": "Не найдено.", "en": "Not found."},
    "forbidden": {"ru": "Недостаточно прав.", "en": "You do not have permission."},
    "unauthorized": {"ru": "Нужно войти.", "en": "Please sign in."},
    "conflict": {"ru": "Конфликт с текущим состоянием.", "en": "Conflicts with current state."},
    "gone": {"ru": "Больше недоступно.", "en": "No longer available."},
    "too_many_requests": {
        "ru": "Слишком много запросов. Попробуйте позже.",
        "en": "Too many requests. Please try again later.",
    },
    "method_not_allowed": {"ru": "Метод не поддерживается.", "en": "Method not allowed."},
    "http_error": {"ru": "Ошибка запроса.", "en": "Request error."},
    "internal_error": {
        "ru": "Внутренняя ошибка. Мы уже знаем о ней.",
        "en": "Internal error. We have been notified.",
    },
}

_HTTP_CODES = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    429: "too_many_requests",
}


class AppError(Exception):
    """Ожидаемая ошибка бизнес-логики. Поднимается в service, ловится здесь."""

    status_code = 400
    code = "http_error"

    def __init__(self, code: str | None = None, details: dict[str, Any] | None = None) -> None:
        self.code = code or self.code
        self.details = details or {}
        super().__init__(self.code)


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"


class GoneError(AppError):
    status_code = 410
    code = "gone"


class TooManyRequestsError(AppError):
    status_code = 429
    code = "too_many_requests"


def request_locale(request: Request) -> str:
    """Язык ответа: язык вошедшего пользователя, иначе Accept-Language, иначе по умолчанию."""
    user_locale = getattr(request.state, "locale", None)
    if user_locale in ("ru", "en"):
        return str(user_locale)
    default = get_settings().default_locale
    header = request.headers.get("accept-language", "")
    for part in header.split(","):
        lang = part.split(";")[0].strip().lower()[:2]
        if lang in ("ru", "en"):
            return lang
    return default


# Язык для текстов внутри ответа (например, причина отказа запроса). Параметр
# ставится последним: язык вошедшего появляется в `request.state` после входа.
RequestLocale = Annotated[str, Depends(request_locale)]


def register_messages(messages: dict[str, dict[str, str]]) -> None:
    """Тексты ошибок модуля. Модуль регистрирует свои коды при импорте.

    Повтор кода — ошибка: два модуля с одним кодом показали бы чужой текст.
    """
    for code, texts in messages.items():
        if code in MESSAGES and MESSAGES[code] != texts:
            raise ValueError(f"error code registered twice: {code}")
        if not texts.get("ru") or not texts.get("en"):
            raise ValueError(f"error code needs ru and en texts: {code}")
        MESSAGES[code] = texts


def error_text(code: str, locale: str) -> str:
    """Текст причины отказа для поля ответа; нет кода — нет текста.

    Кода без текста показываем сам код: общее «ошибка запроса» спрятало бы причину.
    """
    if code not in MESSAGES:
        return code
    return translate(code, locale)


def translate(code: str, locale: str) -> str:
    texts = MESSAGES.get(code) or MESSAGES["http_error"]
    return texts.get(locale) or texts["en"]


def _body(code: str, request: Request, details: Any = None) -> dict[str, Any]:
    return {
        "code": code,
        "message": translate(code, request_locale(request)),
        "details": details if details is not None else {},
    }


# Обработчики принимают Exception: этого требует тип Starlette. Сужаем cast'ом —
# Starlette сама вызывает обработчик только для зарегистрированного класса.
async def _app_error(request: Request, exc: Exception) -> JSONResponse:
    err = cast(AppError, exc)
    return JSONResponse(_body(err.code, request, err.details), status_code=err.status_code)


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    # Только место и тип ошибки: значение поля может быть паролем.
    fields = [
        {"loc": list(err.get("loc", ())), "type": err.get("type", "")}
        for err in cast(RequestValidationError, exc).errors()
    ]
    return JSONResponse(_body("validation_error", request, {"fields": fields}), status_code=422)


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    err = cast(StarletteHTTPException, exc)
    code = _HTTP_CODES.get(err.status_code, "http_error")
    return JSONResponse(_body(code, request), status_code=err.status_code, headers=err.headers)


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    # Текст исключения клиенту не отдаём: в нём бывают SQL и данные.
    log.exception("unhandled_error", path=request.url.path)
    return JSONResponse(_body("internal_error", request), status_code=500)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _unhandled_error)
