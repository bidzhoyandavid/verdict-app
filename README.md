# Verdict

ИИ-ассистент для A/B-тестов: продакт проектирует тест с ассистентом, аналитик одобряет дизайн и вывод, команда получает решение.

> Статус: этап 0 — фундамент. Продукт ещё не работает.

## Быстрый старт (разработка)

Нужны: Docker, Python 3.12+ и `uv`, Node 22+ и `pnpm`.

```bash
# .env в корне — локально, в git не попадает; без него действуют умолчания из backend/verdict/config.py
make up        # всё в Docker: база, миграции, api, worker, фронт, Mailpit
make test      # тесты бэкенда и фронта
make lint      # ruff + mypy strict; oxlint + prettier + tsc
make down      # остановить (данные базы остаются в томе)
make verify    # контрольные наборы этапов 0…UP_TO на чистой базе, отчёт для итерации
```

После `make up`:

| Что | Адрес |
|---|---|
| Фронт | http://localhost:5180 |
| API, документация | http://localhost:8000/api/v1/docs |
| Письма (Mailpit) | http://localhost:8025 |
| База | `localhost:5433`, verdict/verdict |

Код монтируется в контейнеры: правки api и фронта подхватываются на лету, worker перезапускается сам. `make logs` — логи, `make ps` — состояние.

Процессы можно запускать и на хосте (например, под отладчиком): `make migrate`, затем `make api`, `make worker`, `make web` — по одному в терминале.

Без `make` (Windows): те же команды из `Makefile` руками, например

```bash
docker compose -f deploy/compose.dev.yml up -d --build --wait --renew-anon-volumes
uv run --project backend python scripts/verify.py --up-to 0
```

## CI

GitHub Actions (`.github/workflows/ci.yml`): на каждый пуш — линтеры, типы, тесты бэкенда и фронта; на PR в `main` — ещё `verify` и поиск секретов (gitleaks, вся история). Ложные находки gitleaks — в `.gitleaksignore`, каждая с причиной.

## Лицензия

Business Source License 1.1 — см. `LICENSE`.
