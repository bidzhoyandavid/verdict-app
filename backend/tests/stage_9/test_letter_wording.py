"""Письма не склоняют имён и не угадывают пол: «от Анна», «одобрил(а)»."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from verdict.modules.notify import render

pytestmark = pytest.mark.stage_9

TEMPLATES = sorted((Path(render.__file__).parent / "templates").glob("*.ru.*"))
# Предлог перед именем требует падежа, а имя приходит в именительном.
DECLINED = re.compile(r"\b(от|у|для|к|с) \{\{ (actor_name|member_name)")


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_names_are_not_declined_or_gendered(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    assert "(а)" not in text
    assert not DECLINED.search(text)
