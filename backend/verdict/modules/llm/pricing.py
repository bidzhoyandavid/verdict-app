"""Во сколько обошёлся вызов модели (tech-spec 5.4, «Проверить модель»).

Зачем это в продукте: у клиента платит он сам (BYOK), и единственный способ
показать ему расход — считать его у себя по токенам из ответа. Цены провайдера
мы не знаем точно и знать не можем: у крупных клиентов они договорные.
Поэтому здесь не «правда о счёте», а оценка по открытому прайсу, и она
называется оценкой везде, где показывается.

Цены — за миллион токенов, в долларах, на 2026-12. Модель, которой нет в
таблице, не ошибка: стоимость просто не считается (`None`), а вызов работает.
"""

from __future__ import annotations

from dataclasses import dataclass

# Цена за миллион токенов: (вход, выход).
PRICES: dict[str, tuple[float, float]] = {
    # Anthropic
    "claude-opus-4": (15.0, 75.0),
    "claude-sonnet-4": (3.0, 15.0),
    "claude-haiku-4": (0.80, 4.0),
    "claude-3-5-haiku": (0.80, 4.0),
    "claude-3-5-sonnet": (3.0, 15.0),
    # OpenAI
    "gpt-4.1": (2.0, 8.0),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4o": (2.50, 10.0),
    "gpt-4o-mini": (0.15, 0.60),
    "o3": (2.0, 8.0),
    # DeepSeek
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
}

MILLION = 1_000_000


@dataclass(frozen=True, slots=True)
class Cost:
    input_usd: float
    output_usd: float

    @property
    def total_usd(self) -> float:
        return round(self.input_usd + self.output_usd, 6)


def price_of(model: str) -> tuple[float, float] | None:
    """Цена модели по её имени.

    Имена приходят с суффиксами версий и префиксами облаков:
    `claude-sonnet-4-20260514`, `anthropic.claude-sonnet-4-v1:0`,
    `publishers/anthropic/models/claude-sonnet-4`. Поэтому ищется самое длинное
    совпадение по подстроке, а не точное равенство: иначе таблицу пришлось бы
    переписывать на каждый релиз модели.
    """
    lowered = model.lower()
    found = [name for name in PRICES if name in lowered]
    if not found:
        return None
    return PRICES[max(found, key=len)]


def cost_of(*, model: str, input_tokens: int, output_tokens: int) -> Cost | None:
    """Оценка стоимости вызова; `None` — модели нет в таблице цен."""
    price = price_of(model)
    if price is None:
        return None
    input_price, output_price = price
    return Cost(
        input_usd=round(input_tokens / MILLION * input_price, 6),
        output_usd=round(output_tokens / MILLION * output_price, 6),
    )
