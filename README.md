# Verdict

ИИ-ассистент для A/B-тестов: продакт проектирует тест с ассистентом, аналитик одобряет дизайн и вывод, команда получает решение.

> Статус: этап 0 — фундамент. Продукт ещё не работает.

## Быстрый старт (разработка)

Нужны: Docker, Python 3.12+ и `uv`, Node 22+ и `pnpm`.

```bash
cp .env.example .env
make up        # база, воркер, api, фронт, тестовые хранилища, Mailpit
make test      # тесты бэкенда и фронта
make verify    # контрольные наборы этапов
```

## Документы

- Контекст и статус — `docs/CONTEXT.md`
- Что строим — `docs/product/mvp-mlp-spec.md`, экраны — `docs/product/screens-spec.md`
- Как строим — `docs/product/tech-spec.md`; решения, которые его меняют, — `docs/adr/`
- Ход работы — `docs/iterations/`

## Лицензия

Business Source License 1.1 — см. `LICENSE`.
