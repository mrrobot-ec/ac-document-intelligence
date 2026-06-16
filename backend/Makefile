# DocIntel backend — common dev tasks. Run from backend/.
# Requires uv on PATH:  export PATH="$HOME/.local/bin:$PATH"
.DEFAULT_GOAL := help

# DATABASE_URL for migrations: env override wins, else the local compose DB.
DATABASE_URL ?= postgresql+asyncpg://postgres:postgres@localhost:5433/docintel
QUEUE_DATABASE_URL ?= postgresql://postgres:postgres@localhost:5433/docintel
export DATABASE_URL QUEUE_DATABASE_URL

.PHONY: help up migrate dev-api dev-worker test cov lint type openapi eval fmt docs-build docs-serve

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

up: ## Start the Postgres (timescaledb) service in the background
	docker compose -f ../docker-compose.yml up -d db

migrate: ## Apply DB migrations + the Procrastinate queue schema (both idempotent)
	uv run alembic upgrade head
	uv run python -m app.core.queue_schema

dev-api: ## Run the API with autoreload on :8000
	uv run uvicorn app.api:app --reload --port 8000

dev-worker: ## Run the worker (procrastinate consumer + Drive poller)
	uv run python -m app.worker

test: ## Run the test suite quietly
	uv run pytest -q

cov: ## Run tests with the 100% coverage gate on domain + features
	uv run pytest --cov=app/domain --cov=app/features --cov-branch \
		--cov-report=term-missing --cov-fail-under=100

lint: ## Lint with ruff
	uv run ruff check app tests

type: ## Type-check the whole app with mypy --strict
	uv run mypy app

openapi: ## Export the OpenAPI schema to backend/openapi.json (frontend codegen)
	uv run python -m app.export_openapi
	@echo "wrote backend/openapi.json"

eval: ## Run the eval harness on a small sample
	uv run python -m app.features.evals --limit 3

fmt: ## Auto-fix lint issues and format with ruff
	uv run ruff check --fix app tests
	uv run ruff format app tests

docs-build: ## Build the docs site (strict)
	cp openapi.json ../docs/reference/openapi.json
	uv run --group docs mkdocs build --strict -f ../mkdocs.yml

docs-serve: ## Serve the docs site locally
	cp openapi.json ../docs/reference/openapi.json
	uv run --group docs mkdocs serve -f ../mkdocs.yml
