# ADR-0006: Build MinIO from its last community release

Status: accepted. Date: 2026-12-24.

## Context
The specification asks for MinIO as the local S3 store. Its repository is archived and official images are no longer on Docker Hub or Quay.

## Decision
`docker/minio.Dockerfile` builds the release `RELEASE.2025-10-15T17-29-55Z` from its pinned upstream commit and verifies the commit hash. The AGPL-3.0 license is included in the image.

## Options considered
- **A third-party rebuild on Docker Hub**: faster to pull, from a publisher nobody has vetted.
- **SeaweedFS, Garage or RustFS**: maintained alternatives. Each would need its own check of Iceberg and Nessie behavior, and the spec names MinIO.

## Consequences and risks
The first build compiles Go code, which takes a few minutes. There will be no security fixes, which is acceptable for a store bound to localhost and not for production. Reflow uses only the S3 API, so another store is a change of endpoint and credentials.

Enforced by `docker/minio.Dockerfile` and `docker-compose.yml`.
