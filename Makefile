# Команды разработки. `verify` — контрольные наборы этапов 0…UP_TO (ТЗ 17.1).
# `up` — всё в Docker; `api`, `worker`, `web` — те же процессы на хосте (для отладчика).

COMPOSE_DEV := docker compose -f deploy/compose.dev.yml
UP_TO ?= 1
BACKEND := cd backend &&
FRONTEND := cd frontend &&

.PHONY: verify up down logs ps db-up migrate install lint lint-backend lint-frontend \
	test test-backend test-frontend test-e2e api worker web

# Поднимает своё чистое окружение (deploy/compose.test.yml) и убирает его после.
verify:
	uv run --project backend python scripts/verify.py --up-to $(UP_TO)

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
	$(BACKEND) uv run ruff check --config pyproject.toml . ../scripts
	$(BACKEND) uv run ruff format --check --config pyproject.toml . ../scripts
	$(BACKEND) uv run mypy
	$(BACKEND) uv run mypy --strict ../scripts/verify.py

lint-frontend:
	$(FRONTEND) pnpm lint
	$(FRONTEND) pnpm format:check
	$(FRONTEND) pnpm typecheck

test: test-backend test-frontend

test-backend: db-up
	$(BACKEND) uv run pytest

test-frontend:
	$(FRONTEND) pnpm test

# Сквозные сценарии поднимают API, воркер и собранный фронт сами; нужны база и
# Mailpit из dev-стека (`make up`) — адреса задаются в .env разработчика.
test-e2e:
	$(FRONTEND) pnpm build
	$(FRONTEND) pnpm test:e2e

api: migrate
	$(BACKEND) uv run verdict api

worker: migrate
	$(BACKEND) uv run verdict worker

# Фронт на http://localhost:5180; /api, /health, /ready проксируются на `make api`.
web:
	$(FRONTEND) pnpm dev
