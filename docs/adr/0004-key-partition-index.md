# ADR-0004: Key-to-partition index: design, storage and freshness

Status: accepted. Date: 2026-12-24.

## Context
"Customer C101 changed" says nothing about dates. Finding the dates means finding C101 in the fact table, and planning must not start a Spark job.

## Decision
A persisted index maps each normalized key to the fact partitions it occurs in, with row counts. It lives in Postgres as one row per key holding two parallel arrays.

An index answers only if **all** of these hold at the plan's base hash: it is `COMPLETE`; its Iceberg snapshot ID, partition spec and key column types equal the table's; its normalization version is current. Anything else means the lookup is refused and the plan widens ([ADR-0010](0010-conservative-fallback.md)).

A build becomes `COMPLETE` only if indexed rows plus null-key rows equal the row count in the snapshot's metadata, in the same transaction that stores the entries. After a publish, only the rewritten partitions are rescanned. The same row-count check guards that shortcut.

Keys carry their type (`s:101` and `i:101` differ) and are encoded as a JSON array, so composite keys cannot collide.

## Options considered
- **One row per key and partition**: simpler SQL, but 90,000 rows instead of 5,000 for the default demo data, and worse with scale.
- **Iceberg column statistics or Bloom filters**: no extra storage, but min/max ranges on a customer ID match nearly every file, and Bloom filters have to be read from every file.
- **Query the fact table at plan time**: always fresh, at the price of a scan per plan and Spark in the API.
- **Roaring bitmaps**: smaller for dense keys. Worth it only at a scale the demo does not reach.

## Consequences and risks
Any commit to the fact table makes the index stale, even one that touches no relevant key. That is deliberate: "probably still right" is not a basis for skipping partitions. The build streams distinct key/partition pairs through the Spark driver into Postgres, so its size is limited by one process and one database. For very large key counts the index belongs in an Iceberg table.

Enforced by `domain/index.py`, `index/service.py`, `index/builder.py`; tests in `test_keys_and_index.py` and `integration/test_index.py`, including one that compares an incremental refresh with a full rebuild.
