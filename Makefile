# Команды разработки. Этап 0: база, бэкенд, фронт.
# Шаг 5 добавит `up` (всё окружение), шаг 6 — `verify`.

COMPOSE_DEV := docker compose -f deploy/compose.dev.yml
BACKEND := cd backend &&
FRONTEND := cd frontend &&

.PHONY: db-up db-down migrate install lint lint-backend lint-frontend \
	test test-backend test-frontend api worker web

db-up:
	$(COMPOSE_DEV) up -d --wait db

db-down:
	$(COMPOSE_DEV) down

migrate: db-up
	$(BACKEND) uv run alembic upgrade head

install:
	$(BACKEND) uv sync
	$(FRONTEND) pnpm install --frozen-lockfile

lint: lint-backend lint-frontend

lint-backend:
	$(BACKEND) uv run ruff check .
	$(BACKEND) uv run ruff format --check .
	$(BACKEND) uv run mypy

lint-frontend:
	$(FRONTEND) pnpm lint
	$(FRONTEND) pnpm format:check
	$(FRONTEND) pnpm typecheck

test: test-backend test-frontend

test-backend: db-up
	$(BACKEND) uv run pytest

test-frontend:
	$(FRONTEND) pnpm test

api: migrate
	$(BACKEND) uv run verdict api

worker: migrate
	$(BACKEND) uv run verdict worker

# Фронт на http://localhost:5180; /api, /health, /ready проксируются на `make api`.
web:
	$(FRONTEND) pnpm dev
