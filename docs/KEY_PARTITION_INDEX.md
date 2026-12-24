# Key partition index

The key partition index maps each business key of a fact table to the partitions it occurs in, with
row counts. A join-aware plan uses it to find which fact partitions a changed key touches, without
starting Spark during planning. The decision is recorded in
[ADR-0004](adr/0004-key-partition-index.md). The semantics that use it are in
[IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md#join-aware-impact).

Code: `backend/src/reflow/domain/index.py` (validity rules), `domain/keys.py` (normalization),
`index/builder.py` (Spark scans), `index/service.py` (storage, resolver, writer).

## Which indexes exist

An index is needed for each `KEY_FILTERED_JOIN` or `KEY_FILTERED_JOIN_THEN_PARTITION` edge. The index
is on the `via_model` (the fact) and the `via_columns` of that join. `required_indexes` in
`index/service.py` collects them. With the demo manifests, the only one is `silver.orders` on
`customer_id`, required by `gold.daily_customer_revenue` (`config/models/gold.yaml`).

## Build

Two build modes, both run by the worker as `build_index` jobs.

**Full build** (`build_full`). Spark groups the table by the key columns and the partition column and
counts each group. Rows stream to the driver with `toLocalIterator`. The worker normalizes each key
and sums counts per partition, then writes the entries. Null keys are counted separately.

**Incremental refresh** (`refresh`). After a publish, the worker reuses the previous index for the
partitions the run did not rewrite. It rescans only the rewritten partitions and merges. Reuse
requires all of these, or it falls back to a full build:

- the previous index is `COMPLETE`;
- it has no null-key rows;
- it is valid for the table as it was before the publish (same rules as lookup, below);
- the partition spec is unchanged.

The publish enqueues these builds in `_finish_publish` (`services/runs.py`), once per required index
on a model the run rewrote. Each carries `after_run` and the published hash.

A manual rebuild is `POST /api/v1/indexes/rebuild` or `reflow index rebuild <model> <columns>`. It
always runs a full build.

## Completeness check

`IndexWriter.complete` stores the entries and sets `COMPLETE` in one transaction, but only if:

> indexed rows + null-key rows = row count in the snapshot's metadata

If the sum does not match, it raises, and the index is marked `FAILED` with the error text. A reader
never sees part of an index. The incremental path runs the same check, so a wrong assumption about
the rewritten partitions fails the build instead of passing.

## Validity

A lookup uses an index only if `index_problem` returns no problem. The checks, in the order the code
makes them. The first failure is the reason reported:

1. An index exists.
2. Its status is `COMPLETE`.
3. Its snapshot ID equals the table's snapshot at the plan's base hash.
4. Its partition spec equals the table's current spec.
5. The stored type of each key column equals the table's current type.
6. Its normalization version equals the running `NORMALIZATION_VERSION`.

[IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md#when-the-index-may-be-used) lists conditions 2 to 6.

The first failing condition is the reason the planner gives. Any failure means the edge widens (see
[ADR-0010](adr/0010-conservative-fallback.md)).

A commit to the fact table changes its snapshot, so the index is stale from then on, even if the
commit touches no relevant key. A commit to another table does not. The integration test
`test_unrelated_commit_does_not_make_the_index_stale` pins this.

## Lookup

`POST /api/v1/indexes/lookup` takes `model_id`, `columns`, and `keys`. Each key must give exactly the
listed columns. The response has `usable`, `problem`, `index_id`, `snapshot_id`, and one entry per
key with its partitions, or `null` if the key is absent. When the index is not usable, `matches` is
empty.

Inside planning, the same resolver answers with the normalized keys and the partitions as a
`PartitionSet`. A key absent from a valid index means no fact partition is affected, and the plan
says so. A key absent from an invalid index proves nothing, so the whole edge widens.

## Refresh after publish

After a publish that rewrote the fact table, a `build_index` job with `after_run` runs and produces a
new index for the new snapshot. Until that job finishes, the previous index is stale and lookups
refuse it. If the previous index was not valid before the publish, the incremental path is skipped
and a full build runs.

## Normalization

Version 1 (`NORMALIZATION_VERSION` in `domain/keys.py`). Changing anything about it must bump the
version. Every existing index then fails condition 6 until rebuilt.

- A key is a JSON array of `"<tag>:<value>"` strings, with no spaces. Components follow the column
  order of the index, which is sorted by name.
- Tags: `s` for `string`; `i` for `int`, `long` and `bigint`; `d` for `date`. Other types are
  rejected as key types.
- Strings are compared after Unicode NFC. There is no trimming and no case folding. Spark's equi-join
  does neither.
- Integers reject `bool`. Dates accept a `date` or an ISO date string.
- Floats are rejected. A null component is rejected in a change request with `invalid_key`. In an
  index, a row with a null key is counted in `null_key_rows`, not stored.
- Key type is part of the key, so `s:101` and `i:101` differ.
- Because each part is a JSON string, `("a,b","c")` and `("a","b,c")` cannot collide.

Tests: `backend/tests/unit/test_keys_and_index.py` (`test_composite_keys_cannot_collide`,
`test_types_are_part_of_the_key`, `test_strings_match_the_way_spark_matches`,
`test_nulls_and_type_mismatches_are_rejected`).

## Storage

- `key_partition_indexes`: one row per build, with status, snapshot, partition spec, column types,
  normalization version, build mode (`full` or `incremental`), key and entry counts, indexed and null
  row counts, error, and timestamps.
- `key_partition_index_entries`: one row per key, with `partitions` and `row_counts` as parallel
  arrays. The writer inserts in batches of 5000 rows.

Schema details: [DATA_MODEL.md](DATA_MODEL.md).

## Scale limits

From [ADR-0004](adr/0004-key-partition-index.md): the build collects distinct key and partition pairs
on the driver, which is practical up to tens of millions of pairs. Beyond that, the index belongs in
an Iceberg table. The ADR also records the one-row-per-key layout, which keeps the demo at 5,000 rows
where one row per key and partition would need 90,000.

## Related

- [IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md): when the index is used, and the stale-index scenario.
- [ADR-0005](adr/0005-join-semantics.md): which joins are supported.
- [ADR-0010](adr/0010-conservative-fallback.md): what happens when the index cannot be used.
- [API.md](API.md): `/indexes`, `/indexes/rebuild`, `/indexes/lookup`.
