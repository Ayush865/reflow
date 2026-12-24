# ADR-0001: Local-first stack and pinned versions

Status: accepted. Date: 2026-12-24.

## Context
Spark, Scala, the Iceberg runtime, Java, Python and Nessie only work in certain combinations. The stack must run natively on Apple Silicon, for free, with no cloud account.

## Decision
Spark/PySpark 4.1.4, Scala 2.13, Iceberg 1.12.0 (`iceberg-spark-runtime-4.1_2.13`), Java 17, Python 3.12, Nessie 0.110.2, Postgres 17. All versions and sources are in [COMPATIBILITY.md](../COMPATIBILITY.md). Jars are baked into the worker image and checked against their published SHA-1.

Reflow talks to Nessie through its Iceberg REST endpoint (tables) and its v2 API (branches). The Nessie Spark SQL extensions are not used.

## Options considered
- **Spark 4.2**: newer, but Iceberg does not list it as supported.
- **Spark 3.5**: also supported, with a shorter future. Nothing in Reflow needs it.
- **Nessie Spark extensions**: one more artifact that must match both Spark and Scala, for branch operations that two HTTP calls cover.
- **Resolving jars at startup** with `--packages`: smaller image, but the first run needs Maven and can resolve differently later.

## Consequences and risks
The worker image is about 2 GB. Upgrades must move the Spark and Iceberg versions together.

Enforced by `docker/worker.Dockerfile`, `docker/worker-requirements.txt`, `backend/uv.lock`, and `backend/tests/integration/test_catalog_semantics.py`, which fails if an upgrade changes the semantics Reflow relies on.
