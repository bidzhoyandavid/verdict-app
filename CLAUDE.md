# Verdict — правила для ассистента

## Начни отсюда
- `docs/CONTEXT.md` — что за продукт, что решено, на чём остановились. Обнови его в конце сессии.

## Источники правды
- Что строим: `docs/product/mvp-mlp-spec.md` (функции, статусы, правила 15.x, права, этапы раздела 17).
- Экраны: `docs/product/screens-spec.md`.
- Как строим: `docs/product/tech-spec.md`. Отступление от него — только через ADR в `docs/adr/`.
- Старый код (`D:\Startups\verdict\verdict_backend`, `abex`, `verdict front`) — источник для переноса, не для правок. `verdict_ai` не трогать.

## Стек
- Бэкенд: Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic v2, procrastinate, uv.
- Фронт: Vite, React 19, TypeScript strict, React Router 7, TanStack Query/Table, shadcn/ui + Tailwind, RHF + Zod, i18next, pnpm.
- База: PostgreSQL 16. Всё поднимается через `make up`.

## Архитектура
- Модульный монолит: `backend/verdict/modules/<module>/` со слоями `router → service → repo`, плюс `models`, `schemas`, `tasks`.
- Модуль не читает чужие таблицы — только через `service.py` другого модуля.
- Статус теста меняется только через `modules/tests/transitions.py`. Права — только через `modules/org/permissions.py`.
- API не делает долгого и внешнего: хранилища клиента, модель, почта — только в воркере.
- В модель уходят схема, SQL и агрегаты. Строки данных и идентификаторы — никогда. Это обеспечивает код инструментов, а не промпт.
- Статистику считает код (`abex`, `analysis/domain`), не модель.
- Каждый запрос к данным компании фильтруется по `company_id`.

## Тесты
- Новая функция = тесты в том же PR. Метка этапа: `@pytest.mark.stage_N`, Playwright `@stageN`.
- Обязательно для каждого эндпоинта: изоляция компаний и права ролей.
- Перед PR: `make lint test`; перед новым этапом: `make verify` зелёный.

## Работа
- Ветка на задачу (`stage-N/slug`), PR в `main`, слияние после зелёного CI.
- Секреты никогда не коммитятся. Демо-данные только синтетические.
- Комментарии объясняют «почему». Ответы и документы — по-русски; имена в коде — по-английски.
