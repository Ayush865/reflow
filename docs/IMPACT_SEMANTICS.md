# Impact semantics

This is the correctness-critical document. Code in `backend/src/reflow/domain/` implements it and
`backend/tests/unit/` pins every worked example below. If code and this page disagree, one of them
is a bug.

## Vocabulary

| Term | Meaning |
|---|---|
| Changed key set | Business keys whose associated records may have changed |
| Contract set | Every output partition the declared contracts say may now be wrong |
| Write set | Contract partitions that can exist today. Each is replaced **completely** |
| Deferred set | Contract partitions past the data horizon. No output exists there yet, so nothing on disk is wrong. Reported, never silently dropped |
| Read set | Input partitions needed to recompute the write set. Usually larger than the write set |
| Data horizon | The latest day present in any daily table of the same lineage at the base catalog hash. Tables not connected to the changed one do not count, or the last changed day if later |

All ranges are **inclusive at both ends**. A day partition is a calendar date with no timezone
conversion: the business date is decided once, upstream, when the event is written. Buckets are
named by their first day (weeks start on Monday, ISO 8601).

## Affected keys are not a write set

Finding that customer `C101` occurs on three dates does not mean rewriting C101's rows. Reflow's only
write operation replaces whole partitions, so it selects those three **complete** dates, every
customer included, and reads everything needed to rebuild them. A plan reports the keys, the matched
fact rows, the write set and the read set as four separate things.

## Contract rules

`affected(D)` answers "input D changed, which outputs are wrong?". `required(T)` answers "to rebuild
output T, which inputs are read?". They are inverses, and for windows they point in opposite
directions.

| Rule | `affected(D)` | `required(T)` | Exact? |
|---|---|---|---|
| `SAME_PARTITION` | `D` | `T` | yes |
| `ROLLING_WINDOW(lookback=b, lookahead=a)` | `[D-a, D+b]` | `[T-b, T+a]` | yes |
| `CALENDAR_BUCKET(week\|month\|quarter)` | bucket containing `D` | every day in `T` | yes |
| `GLOBAL_DEPENDENCY` | every known output | every known input | yes |
| `KEY_FILTERED_JOIN` | partitions of the fact table containing a changed key | every known input | yes, with a valid index |
| `KEY_FILTERED_JOIN_THEN_PARTITION` | the same, mapped through a second rule | every known input | yes, with a valid index |
| `UNKNOWN_OR_UNSUPPORTED` | every known output | every known input | no: conservative |

A trailing 30-day window is `lookback=29, lookahead=0`: output `T` reads `[T-29, T]`, so input `D`
affects `[D, D+29]`, which is 30 dates.

"Every known output" on a table with no partitions is an **error**, not an empty set. For a
recomputed table it also includes partitions that are empty today but that its declared inputs could
fill, up to the data horizon: new data or new logic can put rows on a day that had none.

## Join-aware impact

A `KEY_FILTERED_JOIN` edge goes from a dimension to an output that joins it to a fact table. The
contract names the fact (`via_model`) and the key columns on both sides. The planner:

1. takes the changed keys from the change request, normalized to typed values;
2. checks that the key index of the fact table is usable (below);
3. unions the fact partitions of all changed keys;
4. for `..._THEN_PARTITION`, maps them through the declared second rule.

`via_model` must also be a direct dependency of the downstream model. So if the same plan rewrites
fact partitions, their impact arrives through the fact's own edge, and the index only has to describe
partitions that are not being rewritten.

**Supported:** equi-joins, one-to-many dimension-to-fact, one or many keys, composite keys.
**Not supported, declared as `UNKNOWN_OR_UNSUPPORTED`:** non-equi joins, UDF joins, fuzzy matching,
many-to-many bridges.

Changed keys apply only to edges leaving the changed model, and only if that model is a source. If an impacted model further downstream
feeds a key-filtered join, its changed keys are unknown and the edge widens to every known partition.

### When the index may be used

All must hold; otherwise the index is ignored, the edge widens to every known output partition, and
the plan states which condition failed:

1. an index exists and its status is `COMPLETE`;
2. its snapshot equals the fact table's snapshot at the plan's base catalog hash;
3. its partition spec equals the table's current spec;
4. its key column types equal the table's current types;
5. its normalization version equals the running code's.

A key that is absent from a valid index affects nothing, and the plan says so. A key that is absent
from an *invalid* index proves nothing.

### Unused attributes

An edge may declare `columns_used`. If a `DIMENSION_ATTRIBUTE_CORRECTION` lists `changed_columns` and
none is used by an edge, that edge has no impact. Without the declaration every column is assumed used.

Keys and columns describe an edit to stored rows, so this narrowing applies only to a changed
**source**. If the changed model is itself recomputed, rebuilding it from its inputs may change more
than the request says, and its partitions count as changed in full.

### Key corrections on a partitioned table

The index of a partitioned **source** gives the starting partitions of a key correction, unless the
partition column is among the changed columns: a row that moved to another day left no trace of the
day it came from. For a recomputed table the index describes the old, wrong output, which cannot show
where corrected rows belong. Both cases widen to all history. Submit partitions instead of keys if
they are known.

## Change types

| Change type | Required input | Starting scope |
|---|---|---|
| `SOURCE_PARTITION_CORRECTION` | `changed_partitions` | those partitions |
| `LATE_ARRIVING_DATA` | `changed_partitions` as **business** dates | those partitions |
| `BUSINESS_KEY_CORRECTION` | `changed_keys`; list old and new values when the key itself changed | the keys |
| `DIMENSION_ATTRIBUTE_CORRECTION` | `changed_keys`, `changed_columns` | the keys |
| `TRANSFORMATION_LOGIC_CHANGE` | target logic version | the model's `logic_change_scope`, default `ALL_HISTORY` |
| `SCHEMA_CHANGE` | `changed_columns` | all history of the model |

Narrowing a logic-change scope needs a written reason, which is stored in the audit trail. The new
version then applies to exactly that scope from now on ([ADR-0012](adr/0012-logic-timelines.md)).
`effective_from` does **not** narrow a key correction: the demo dimension holds current values only,
so a corrected attribute applies to every historical join.

## Propagation

Models are visited in topological order. For each edge from an impacted upstream, the rule is applied
to the upstream's **contract** set (not its write set) and results are unioned. In an acyclic graph
one ordered pass reaches the fixed point; a test re-applies every edge and asserts nothing new
appears. Every contributing edge keeps its trace, so a partition reached twice has two explanations.

If a model's contract set exceeds `max_partitions_per_model`, it becomes a full refresh with a
warning. It is never truncated.

## Confidence

`EXACT_WITHIN_CONTRACT`: every edge used was exact. `CONSERVATIVE`: at least one was widened. Exact
always means "given the declared contracts are true"; the correctness oracle is what tests that.

## Worked scenarios (default demo data)

Data covers 2026-09-01 to 2026-11-30: 91 days, 3 months. `C101` orders on exactly 2026-10-01,
2026-10-05 and 2026-10-20.

### A. Customer correction, valid index

| Model | Write set | Partitions | Of |
|---|---|---:|---:|
| `gold.daily_customer_revenue` | 10-01, 10-05, 10-20 | 3 | 91 |
| `gold.customer_revenue_30d` | 10-01 → 11-18 | 49 | 91 |
| `gold.monthly_region_revenue` | 2026-10 | 1 | 3 |

Rolling: `[10-01,10-30] ∪ [10-05,11-03] ∪ [10-20,11-18]`. Its read set starts 29 days before the
first output: 09-02 → 11-18.

### B. Source partition correction on 2026-10-10

`silver.orders` 10-10; daily 10-10; rolling 10-10 → 11-08 (30); monthly 2026-10. Rolling reads
09-11 → 11-08 (59 days), twice what it writes.

### C. Logic change on `gold.daily_customer_revenue`, `ALL_HISTORY`

Daily 91, rolling 91, monthly 3. The rolling contract also covers 12-01 → 12-29, which is deferred.

### Stale index

After any commit to `silver.orders` the index snapshot no longer matches. The same request as A then
selects all 91 / 91 / 3 partitions, confidence `CONSERVATIVE`. Rebuilding restores A.
