# Decisions

Each record states the context, the options, the decision, its risks, and the code and tests that enforce it. They live in `docs/adr/`.

| ADR | Decision | Required topic |
|---|---|---|
| [0001](adr/0001-version-matrix.md) | Local-first stack and pinned versions | 9 |
| [0002](adr/0002-not-an-orchestrator.md) | Impact-analysis engine, not an orchestrator | 1 |
| [0003](adr/0003-declared-contracts.md) | Declared contracts, never inferred | 2 |
| [0004](adr/0004-key-partition-index.md) | Key-to-partition index | 3 |
| [0005](adr/0005-join-semantics.md) | Supported join-aware impact | 4 |
| [0006](adr/0006-minio-from-source.md) | MinIO built from source | |
| [0007](adr/0007-read-set-write-set-and-cost.md) | Read sets, write sets and strategy selection | 5, 6 |
| [0008](adr/0008-correctness-oracle.md) | Certification against a full recomputation | 7 |
| [0009](adr/0009-isolation-and-publish.md) | Branch isolation and compare-and-swap publishing | 8 |
| [0010](adr/0010-conservative-fallback.md) | Conservative fallback | 10 |
| [0011](adr/0011-durable-queue-in-postgres.md) | Leased job queue in Postgres | |
| [0012](adr/0012-logic-timelines.md) | Logic versions per partition | |
