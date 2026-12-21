"""Числа для JSONB: NaN и бесконечность в JSON не ходят."""

from __future__ import annotations

import math
from typing import Any


def clean(value: Any) -> float | None:
    """Число как есть; NaN и бесконечность — пусто: «не посчитать», а не 0."""
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None
