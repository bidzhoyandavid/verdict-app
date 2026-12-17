"""Отказы модели: стабильный код + причина, с которой человек может что-то сделать.

Идея из старого `llm.py`: сырой ответ провайдера (JSON, request_id) пользователю
не показываем — аналитик, у которого кончились деньги на счёте, читал его как
поломку продукта. Сырой текст остаётся в `detail` для логов и журнала.
Разбор ошибок конкретного API в эти коды — в провайдерах (этап 4).
"""

from __future__ import annotations

from enum import StrEnum


class LLMErrorCode(StrEnum):
    NOT_CONFIGURED = "llm_not_configured"
    UNSUPPORTED_PROVIDER = "llm_unsupported_provider"
    AUTH = "llm_auth"
    NO_MODEL_ACCESS = "llm_no_model_access"
    OUT_OF_CREDIT = "llm_out_of_credit"
    RATE_LIMITED = "llm_rate_limited"
    OVERLOADED = "llm_overloaded"
    CONTEXT_TOO_LONG = "llm_context_too_long"
    UNAVAILABLE = "llm_unavailable"
    BAD_RESPONSE = "llm_bad_response"


MESSAGES: dict[LLMErrorCode, dict[str, str]] = {
    LLMErrorCode.NOT_CONFIGURED: {
        "ru": "Модель не настроена: укажите провайдера и ключ.",
        "en": "The model is not configured: set the provider and key.",
    },
    LLMErrorCode.UNSUPPORTED_PROVIDER: {
        "ru": "Этот провайдер модели пока не поддерживается.",
        "en": "This model provider is not supported yet.",
    },
    LLMErrorCode.AUTH: {
        "ru": "Ключ API модели отклонён.",
        "en": "The model API key was rejected.",
    },
    LLMErrorCode.NO_MODEL_ACCESS: {
        "ru": "У ключа нет доступа к этой модели.",
        "en": "The key has no access to this model.",
    },
    LLMErrorCode.OUT_OF_CREDIT: {
        "ru": "На счёте провайдера модели закончились средства — пополните баланс.",
        "en": "The model provider account is out of credit — top it up.",
    },
    LLMErrorCode.RATE_LIMITED: {
        "ru": "Превышен лимит запросов к модели — попробуйте через минуту.",
        "en": "The model rate limit was hit — try again in a minute.",
    },
    LLMErrorCode.OVERLOADED: {
        "ru": "Модель перегружена на стороне провайдера — попробуйте позже.",
        "en": "The model is overloaded on the provider side — try again later.",
    },
    LLMErrorCode.CONTEXT_TOO_LONG: {
        "ru": "Запрос длиннее, чем помещается в контекст модели.",
        "en": "The request is longer than the model context.",
    },
    LLMErrorCode.UNAVAILABLE: {
        "ru": "Модель не ответила: нет связи или истекло время ожидания.",
        "en": "The model did not answer: no connection or timed out.",
    },
    LLMErrorCode.BAD_RESPONSE: {
        "ru": "Модель вернула ответ, который не удалось разобрать.",
        "en": "The model returned a response that could not be parsed.",
    },
}


class LLMError(Exception):
    """Ожидаемый отказ модели. Пишется в журнал вызовов и показывается человеку."""

    def __init__(self, code: LLMErrorCode, detail: str = "") -> None:
        self.code = code
        # Обрезка не косметическая: ответ провайдера бывает целым JSON-документом.
        self.detail = detail.strip()[:500]
        super().__init__(f"{code}: {self.detail}" if self.detail else str(code))

    def message(self, locale: str) -> str:
        texts = MESSAGES[self.code]
        return texts.get(locale, texts["en"])
