# Команды разработки. Этап 0, шаг 2: база и бэкенд.
# Шаг 5 добавит `up` (всё окружение), шаг 6 — `verify`.

COMPOSE_DEV := docker compose -f deploy/compose.dev.yml
BACKEND := cd backend &&

.PHONY: db-up db-down migrate lint test api worker

db-up:
	$(COMPOSE_DEV) up -d --wait db

db-down:
	$(COMPOSE_DEV) down

migrate: db-up
	$(BACKEND) uv run alembic upgrade head

lint:
	$(BACKEND) uv run ruff check .
	$(BACKEND) uv run ruff format --check .
	$(BACKEND) uv run mypy

test: db-up
	$(BACKEND) uv run pytest

api: migrate
	$(BACKEND) uv run verdict api

worker: migrate
	$(BACKEND) uv run verdict worker
