# Команды разработки. Этап 0: окружение, бэкенд, фронт; шаг 6 добавит `verify`.
# `up` — всё в Docker; `api`, `worker`, `web` — те же процессы на хосте (для отладчика).

COMPOSE_DEV := docker compose -f deploy/compose.dev.yml
BACKEND := cd backend &&
FRONTEND := cd frontend &&

.PHONY: up down logs ps db-up migrate install lint lint-backend lint-frontend \
	test test-backend test-frontend api worker web

# --renew-anon-volumes: node_modules фронта берутся из свежего образа, а не из старого тома.
up:
	$(COMPOSE_DEV) up -d --build --wait --renew-anon-volumes

down:
	$(COMPOSE_DEV) down

logs:
	$(COMPOSE_DEV) logs -f --tail=100

ps:
	$(COMPOSE_DEV) ps

db-up:
	$(COMPOSE_DEV) up -d --wait db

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
