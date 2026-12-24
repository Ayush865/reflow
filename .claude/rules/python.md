---
paths:
  - "backend/**/*.py"
  - "demo/**/*.py"
---

# Python rules (Reflow)

- Python 3.12 target. Type hints on all production code; `mypy` must pass on `backend/src`.
- Pydantic models at every API and CLI boundary. Do not pass raw dicts across module boundaries in new code.
- `backend/src/reflow/domain/` is pure: no I/O, no Spark, no network, no clock reads. Catalog facts come in as arguments.
- Keep modules small and in their spec-defined package (api, cli, domain, registry, persistence, catalog, execution, spark, validation, audit).
- Route handlers stay thin: validate input, call a service, map errors. No business logic in `api/`.
- Use Alembic for every schema change. Never edit an applied migration.
- Logs are structured JSON. Include `run_id`, `task_id`, `model_id`, `branch_name`, `attempt` where they apply.
- Never log row contents or raw business key values. Log IDs, counts, and metadata.
- Do not leave `TODO`, `NotImplemented`, or hard-coded success returns in a core path. Mocks belong in unit tests only.
- Errors: raise typed exceptions from `domain/errors.py`. Do not swallow exceptions around a write.
- Conservative default: when a required input is missing, widen or refuse. Never default to the smaller set.
- Lint and format with `ruff`. Keep imports sorted; no wildcard imports.
- Tests live in `backend/tests/{unit,integration,e2e}`. Pure logic gets unit tests; anything touching Spark, Iceberg, Nessie, or Postgres gets an integration test.
- Do not add a dependency without recording the reason in the ADR index or the compatibility doc.
- Secrets come from environment variables loaded from `.env`. Never hard-code a credential, even a dev one.
