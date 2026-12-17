"""Типы фронта из OpenAPI бэкенда (tech-spec 9): `python scripts/api_types.py`.

    uv run --project backend python scripts/api_types.py

Схему берём у самого приложения, а не у запущенного сервера: генерация не
должна требовать поднятой базы. Результат — `frontend/src/api/schema.d.ts`,
он коммитится: без него не проходит tsc, а тесты фронта не поднимают бэкенд.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
OUT = FRONTEND / "src" / "api" / "schema.d.ts"


def openapi() -> dict[str, object]:
    # Импорт здесь: модуль настраивает логи при импорте приложения.
    os.environ.setdefault("APP_ENV", "dev")
    sys.path.insert(0, str(ROOT / "backend"))
    from verdict.main import create_app

    schema: dict[str, object] = create_app().openapi()
    return schema


# Генератор живёт в своём пакете (frontend/tools/openapi-types): ему нужен
# TypeScript 5, а приложение собирается седьмым. Установка — `pnpm install --dir`.
GENERATOR = FRONTEND / "tools" / "openapi-types"
CLI = GENERATOR / "node_modules" / "openapi-typescript" / "bin" / "cli.js"


def main() -> int:
    node = shutil.which("node")
    if node is None:
        print("нужен node")
        return 1
    if not CLI.exists():
        print(f"сначала: pnpm install --dir {GENERATOR.relative_to(ROOT)}")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        schema_path = Path(tmp) / "openapi.json"
        schema_path.write_text(json.dumps(openapi(), ensure_ascii=False), encoding="utf-8")
        result = subprocess.run(  # noqa: S603
            [node, str(CLI), str(schema_path), "-o", str(OUT)],
            cwd=FRONTEND,
            check=False,
        )
    if result.returncode != 0:
        return result.returncode
    print(f"типы записаны: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
