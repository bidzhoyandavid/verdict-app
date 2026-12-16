# Verdict

ИИ-ассистент для A/B-тестов: продакт проектирует тест с ассистентом, аналитик одобряет дизайн и вывод, команда получает решение.

> Статус: этап 0 — фундамент. Продукт ещё не работает.

## Быстрый старт (разработка)

Нужны: Docker, Python 3.12+ и `uv`, Node 22+ и `pnpm`.

```bash
# .env в корне — локально, в git не попадает; без него действуют умолчания из backend/verdict/config.py
make up        # база, воркер, api, фронт, тестовые хранилища, Mailpit
make test      # тесты бэкенда и фронта
make verify    # контрольные наборы этапов
```

Сейчас готовы каркасы бэкенда и фронта (этап 0, шаги 2–4); `make up` и `make verify` появятся на шагах 5–6. Что уже работает:

```bash
make install   # зависимости бэкенда (uv) и фронта (pnpm)
make migrate   # поднять базу в Docker и применить миграции
make test      # тесты бэкенда на настоящем PostgreSQL + тесты фронта (Vitest)
make lint      # ruff + mypy strict; oxlint + prettier + tsc
make api       # http://127.0.0.1:8000/health, /ready, /api/v1/docs
make worker    # воркер очереди
make web       # фронт на http://localhost:5180 (API проксируется на make api)
```

Без `make` (Windows): те же команды из `Makefile` руками, например

```bash
docker compose -f deploy/compose.dev.yml up -d --wait db
cd backend
uv run alembic upgrade head
uv run pytest
uv run verdict api
cd ../frontend
pnpm install
pnpm test
pnpm dev
```

## Лицензия

Business Source License 1.1 — см. `LICENSE`.
