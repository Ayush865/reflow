SHELL := /bin/bash
CLI := docker compose exec -T api reflow

.DEFAULT_GOAL := help
.PHONY: help up down destroy health migrate logs seed reset demo-a demo-b demo-c demo-stale demo-fault \
        add-tables show lint typecheck test test-integration test-frontend e2e check

help: ## List targets
	@grep -hE '^[a-z0-9-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

# The frontend tools need Node 24, so they run in the image that also builds the UI.
NODE = docker run --rm -v "$(CURDIR)/frontend:/app" -w /app node:24-alpine \
	sh -c '[ -d node_modules ] || npm ci; eval "$$0"'

.env:
	cp .env.example .env

up: .env ## Build and start the whole stack, and wait until it is healthy
	docker compose up --build --detach --wait --wait-timeout 600 minio postgres nessie api worker frontend

down: .env ## Stop the stack and keep its data
	docker compose down

destroy: .env ## Stop the stack and DELETE its data volumes
	docker compose down --volumes

health: ## Check every dependency
	$(CLI) health

migrate: ## Apply database migrations
	docker compose run --rm migrate

logs: ## Follow API and worker logs
	docker compose logs --follow api worker

seed: ## Create the demo data (fails if data exists)
	$(CLI) demo seed

reset: ## DROP the demo tables and create them again
	$(CLI) demo seed --reset

add-tables: ## Add your own tables, for example: make add-tables FROM=examples/lemonade
	scripts/add-tables.sh $(FROM)

show: ## Print a table, for example: make show TABLE=gold.monthly_region_revenue [DAY=2026-11-01]
	@docker compose run --rm -T --no-deps -e REFLOW_SPARK_DRIVER_MEMORY=1g worker \
		python - $(TABLE) $(DAY) < scripts/show_table.py 2> >(grep '^Problem:' >&2)

demo-a: ## Customer moves region: join-aware impact, certified, published
	scripts/demo.sh a
demo-b: ## One day of orders was wrong: rolling-window impact
	scripts/demo.sh b
demo-c: ## The revenue formula changes: all history
	scripts/demo.sh c
demo-stale: ## Stale key index: conservative fallback, rebuild, narrow again
	scripts/demo.sh stale
demo-fault: ## Sabotaged runs: certification must fail and block publishing
	scripts/demo.sh fault

lint: ## Lint and check formatting
	cd backend && uv run ruff check . ../demo && uv run ruff format --check . ../demo
	$(NODE) 'npm run lint'

typecheck: ## Type-check backend and frontend
	cd backend && uv run mypy
	$(NODE) 'npm run typecheck'

test: ## Backend unit tests
	cd backend && uv run pytest tests/unit

test-frontend: ## Frontend unit tests
	$(NODE) 'npm test'

test-integration: ## Spark/Iceberg/Nessie tests in a throwaway stack
	scripts/test-stack.sh integration

e2e: ## All demo scenarios through the public API, in a throwaway stack
	scripts/test-stack.sh e2e

check: lint typecheck test test-frontend ## Everything that needs no running stack
