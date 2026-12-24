---
name: verify-local-stack
description: "Check that the local Reflow stack (Postgres, Nessie, MinIO, API, worker, UI) is up and healthy, and run the test layers that need no stack or need a throwaway one. Use when the user asks whether the stack works, after `make up`, or before a demo."
---

# Verify the local stack

Use the real make targets. Do not print `.env` (it holds local credentials).

1. Start or confirm the stack:
   - `make up` builds and starts everything, and waits for health. It copies `.env.example` to `.env` if there is none.
   - `docker compose ps` shows each service's state.
2. Check every dependency:
   - `make health` runs `reflow health` and exits 1 if any check is down.
   - `curl -fsS http://127.0.0.1:8400/health/ready` returns 200 when the database and catalog are reachable. A missing worker is reported but does not fail readiness.
   - `curl -fsS http://127.0.0.1:8400/api/v1/system/info` shows the worker list, queued jobs and production hash.
3. If a check is down, read the logs with `make logs` (API and worker). Nessie readiness depends on MinIO and Postgres, so check those first.
4. Run the tests that match the question:
   - `make check`: lint, type checks, unit tests and frontend tests. No running stack needed.
   - `make test-integration`: Spark, Iceberg and Nessie tests in a throwaway project named `reflow-test`.
   - `make e2e`: the HTTP scenarios, in the same throwaway project.
5. Report the exact target, its exit status, and any failing test names. Do not claim a check passed unless its output shows it.

Ports default to 3400 (UI), 8400 (API), 19120 (Nessie), 9400 and 9401 (MinIO), 5440 (Postgres). They can be changed in `.env`.
