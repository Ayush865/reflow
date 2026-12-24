# ADR-0009: Branch isolation, and publishing by compare-and-swap

Status: accepted. Date: 2026-12-24.

## Context
A backfill changes several tables that must become visible together, or not at all. Production may move while it runs.

## Decision
Each run writes to a Nessie branch created from the plan's exact base commit. Publishing is one *assign* of `main` from that base commit to the certified candidate commit. Nessie answers 409 unless `main` is still exactly at the base.

**Merge is not used.** Tested on the pinned version: a merge with a stale expected hash succeeds whenever the two sides touched different tables. It would silently combine a certified candidate with data it was never checked against, for example rebuilt revenue with a dimension that changed in the meantime.

The gate, checked on the server under a row lock, requires: state `READY_TO_PUBLISH`, a certification with no failed blocker, acknowledged warnings, a candidate branch still at the certified commit, `main` still at the base, and models, contracts and transform code unchanged since the plan.

Moving the catalog and recording it in Postgres cannot be one transaction. The catalog move is the commit point. If the process dies in between, publishing again finds the certified commit in `main`'s history and only finishes the records. Until then nothing can be planned, and the run cannot be rejected: the recorded logic versions are not yet those of production.

Partitions are replaced with a static overwrite. A dynamic overwrite would keep a partition that recomputes to zero rows. Iceberg accepts rows outside a static predicate, so the executor filters its output to the planned partitions first.

## Options considered
- **Merge**: see above.
- **Iceberg branches and write-audit-publish**: isolation per table, so several tables cannot be published together.
- **Rebase automatically when `main` moved**: convenient, but the result would be uncertified.

## Consequences and risks
Any production commit, even an unrelated one, makes an open run stale. That is safe and can be annoying on a busy catalog. The remedy is re-planning, which reuses the change request. Atomicity ends at the catalog: a query that started before the publish finishes on the old snapshot.

Enforced by `catalog/nessie.py` (`publish`), `services/runs.py` (`publish_run`), `spark/recompute.py`; tests in `integration/test_catalog_semantics.py` and `integration/test_runs.py`.
