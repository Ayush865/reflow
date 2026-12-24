# Implementation plan

**Goal:** given a data correction or logic change, find the smallest provably safe set of output
partitions, choose a valid strategy, recompute in isolation, and certify against an independent
reference before publishing.

**Sources of truth, highest first:** `REVISED_PRODUCT_DIRECTION.md`, `PROJECT_BUILD_SPEC.md`,
`CLAUDE.md`. Semantics: [IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md).

## Decisions that shape the code

| Topic | Decision |
|---|---|
| Planner | Pure functions. No I/O, no Spark. All catalog facts arrive as arguments |
| Catalog facts at plan time | PyIceberg reads Iceberg metadata in the API; no JVM there |
| Publish | Nessie *assign* `main@base → candidate`, a compare-and-swap. Not *merge*, which only rejects content conflicts |
| Writes | Static `overwrite(filter)` on planned partitions. Not dynamic overwrite, which leaves a partition untouched when it recomputes to zero rows |
| Transforms | `run(ctx) -> DataFrame`. The same code runs with a restricted read set (selective) or unrestricted (oracle) |
| Oracle | Recomputes each impacted table in full from base inputs, ignoring plan and index, then compares **every** partition, not only planned ones. An omitted partition is therefore visible |
| Logic versions | Entrypoints per version in the manifest; the active version advances when a run publishes |
| Queue | Postgres `FOR UPDATE SKIP LOCKED`, leases, heartbeats, fencing epoch |

## Phases

- [x] **0 Design** semantics, ADRs, agents, compatibility matrix
- [x] **1 Platform** Compose stack, migrations, health, deterministic demo data
- [x] **2 Impact engine** contracts, rules, propagation, provenance
- [x] **3 Key index** build, freshness, lookup, refresh, fallback
- [x] **4 Optimizer** selective / range / full, estimates, actuals
- [x] **5 Execution** candidate branch, durable tasks, retries, stale-head protection
- [x] **6 Certification** oracle, untouched partitions, fault injection, certificate
- [x] **7 UI, CLI, API**
- [x] **8 Hardening** e2e scenarios, clean-install check, measured benchmark

## Inputs most likely to bite

| Input | Expected behavior | Pinned by |
|---|---|---|
| Recompute yields zero rows for a planned partition | Partition is cleared, not left stale | integration: overwrite-empty |
| Unrelated table commits to main during a run | Publish refused as stale | integration: publish CAS |
| Key is null, or an int where the column is a string | Rejected with a clear message | unit: keys |
| API dies after moving main but before saving | Next publish call recognises main already has the candidate | integration: publish recovery |
| A zombie worker commits after its lease expired | Candidate head no longer matches the certified hash; publish refused | integration: zombie commit |
