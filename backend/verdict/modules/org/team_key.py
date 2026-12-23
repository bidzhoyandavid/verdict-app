"""Сокращение команды для номеров тестов: Growth → GR, тест GR-001.

Предлагает код, решает человек: сокращение можно поменять в карточке команды.
Уже выданные номера при этом не меняются — на них ссылаются письма и задачи.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from string import ascii_uppercase

KEY_PATTERN = r"^[A-Z][A-Z0-9]{1,4}$"
FALLBACK = "TM"
# Устоявшиеся сокращения, которые из букв слова сами не выводятся.
KNOWN = {"MARKETING": "MK"}
VOWELS = frozenset("AEIOUY")

_LETTERS = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
_LATIN = "a,b,v,g,d,e,e,zh,z,i,i,k,l,m,n,o,p,r,s,t,u,f,h,c,ch,sh,sh,,y,,e,yu,ya"
_TO_LATIN = str.maketrans(dict(zip(_LETTERS, _LATIN.split(","), strict=True)))


def _words(name: str) -> list[str]:
    return re.findall(r"[A-Z]+", name.lower().translate(_TO_LATIN).upper())


def _candidates(name: str) -> Iterator[str]:
    words = _words(name)
    if words:
        whole = "".join(words)
        if whole in KNOWN:
            yield KNOWN[whole]
        if len(words) > 1:
            yield "".join(word[0] for word in words[:3])
        rest = whole[1:]
        yield from (whole[0] + char for char in rest if char not in VOWELS)
        yield from (whole[0] + char for char in rest)
    first = words[0][0] if words else FALLBACK[0]
    if not words:
        yield FALLBACK
    yield from (first + char for char in ascii_uppercase)
    yield from (f"{first}{number}" for number in range(2, 10_000))


def suggest(name: str, taken: Collection[str] = ()) -> str:
    """Первое свободное сокращение: сначала похожие на название."""
    return next(key for key in _candidates(name) if key not in taken)
