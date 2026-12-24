# Compatibility

The versions below are pinned in the repository. Upgrades must move the Spark, Scala and Iceberg
versions together ([ADR-0001](adr/0001-version-matrix.md)). The test that guards the semantics Reflow
relies on is `backend/tests/integration/test_catalog_semantics.py`.

## Pinned versions

| Component | Version | Where it is pinned | Official reference |
|---|---|---|---|
| Apache Spark (PySpark) | 4.1.4 | `docker/worker-requirements.txt` | [Spark 4.1.4 docs](https://spark.apache.org/docs/4.1.4/) |
| Scala binary version | 2.13 | Artifact suffix `_2.13` in `docker/worker.Dockerfile` | Scala version named by the Iceberg artifact. |
| Apache Iceberg Spark runtime | 1.12.0, `iceberg-spark-runtime-4.1_2.13` | `ARG ICEBERG_VERSION` in `docker/worker.Dockerfile` | [Multi-engine support](https://iceberg.apache.org/multi-engine-support/), [Releases](https://iceberg.apache.org/releases/) |
| Iceberg AWS bundle | 1.12.0, `iceberg-aws-bundle` | `docker/worker.Dockerfile` | [Releases](https://iceberg.apache.org/releases/) |
| Project Nessie server | 0.110.2, `ghcr.io/projectnessie/nessie:0.110.2` | `docker-compose.yml` | [Iceberg with Spark](https://projectnessie.org/iceberg/spark/), [Try Nessie](https://projectnessie.org/guides/try-nessie/) |
| MinIO server | `RELEASE.2025-10-15T17-29-55Z`, built from commit `9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a` | `docker/minio.Dockerfile` | [MinIO source](https://github.com/minio/minio) |
| Java | 17 (Temurin JRE) | `eclipse-temurin:17-jre` in `docker/worker.Dockerfile` | |
| Python | 3.12 (`>=3.12,<3.13`) | `backend/pyproject.toml`; `python:3.12-slim-bookworm` in the Dockerfiles | |
| PostgreSQL | 17 | `postgres:17-alpine` in `docker-compose.yml` | |
| Node.js | 24 | `node:24-alpine` in `docker/frontend.Dockerfile`; `engines` in `frontend/package.json` | |
| nginx | 1.29 | `nginx:1.29-alpine` in `docker/frontend.Dockerfile` | |
| uv | 0.10.12 | Copied from `ghcr.io/astral-sh/uv:0.10.12` in the Dockerfiles | |
| Go (MinIO build) | 1.24 | `golang:1.24-alpine` in `docker/minio.Dockerfile` | |
| Alpine (MinIO runtime) | 3.22 | `docker/minio.Dockerfile` | |

## Backend Python dependencies

From `backend/pyproject.toml`. The lock file is `backend/uv.lock`.

| Package | Pin |
|---|---|
| fastapi | 0.168.4 |
| uvicorn | 0.58.0 |
| pydantic | 2.14.4 |
| pydantic-settings | >=2.10, <3 |
| sqlalchemy | 2.1.10 |
| alembic | 1.20.1 |
| psycopg[binary] | 3.3.11 |
| httpx | >=0.28, <1 |
| typer | 0.29.5 |
| pyyaml | >=6.0.2, <7 |
| pyiceberg[pyarrow] | >=0.10, <1 |
| boto3 | >=1.40, <2 |

The worker image installs the same lock file, then `docker/worker-requirements.txt`, which adds
`pyspark==4.1.4`.

## Jar integrity

The worker image downloads the two Iceberg jars from Maven Central and checks each against its published
SHA-1 with `sha1sum -c`. The build fails on a mismatch ([ADR-0001](adr/0001-version-matrix.md)).

## Tested platform

The combination above was run on Apple Silicon (arm64). amd64 is untested. The proof is
`make test-integration` (and `make e2e` for the HTTP scenarios), which run in a throwaway stack. See
[TESTING.md](TESTING.md).

## Notes

- Reflow talks to Nessie through its Iceberg REST endpoint for tables and its v2 API for branches. It
  does not use the Nessie Spark SQL extensions ([ADR-0001](adr/0001-version-matrix.md)).
- MinIO has no official images. The image is built from the release tag's commit and includes the
  AGPL license file ([ADR-0006](adr/0006-minio-from-source.md)).
- Spark 4.2 and Spark 3.5 were considered and not used ([ADR-0001](adr/0001-version-matrix.md)).
