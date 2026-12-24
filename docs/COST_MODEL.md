# Cost model

The cost model chooses how each model is rebuilt: selected partitions (`SELECTIVE`), one contiguous
range (`RANGE`), or the whole table (`FULL`). It estimates seconds for each valid choice and picks
one by the rule in [Choosing](#choosing). The design is in
[ADR-0007](adr/0007-read-set-write-set-and-cost.md). Code: `backend/src/reflow/domain/estimation/`
(`optimizer.py`, `facts.py`), `backend/src/reflow/services/planning.py` (history), and
`config/resource-profiles/laptop.yaml` (inputs).

Estimates are not measurements. Every estimate carries its inputs and a provenance label. Measured
values are recorded per run in `run_measurements` and shown next to the estimate in the certificate.

## Strategies

| Strategy (code name) | Write set | Tasks |
|---|---|---|
| `SELECTIVE_PARTITION_RECOMPUTE` | The model's write set, exactly the partitions impact selected. | The write set split into chunks: at most `max_partitions_per_task` partitions and at most `max_ranges_per_task` separate runs per task. |
| `PARTITION_RANGE_RECOMPUTE` | The smallest contiguous range covering the write set (its hull). | Same chunking as `SELECTIVE`, applied to the hull. |
| `FULL_TABLE_RECOMPUTE` | Every known partition of the model, plus the write set. | One task. |

Validity:

- An unpartitioned model has only one partition, so `SELECTIVE` and `RANGE` are invalid.
- If the impact is a full refresh (`full_refresh`), `SELECTIVE` and `RANGE` are invalid.
- `FULL` is always valid.

Invalid strategies lose however cheap they look. A decision with one valid strategy says why the
others are invalid.

## The formula

From the module docstring of `optimizer.py`, evaluated over the exact tasks the executor would run:

```
seconds = tasks x startup
        + bytes_read / read_throughput
        + max(bytes_written, parallelism x largest_partition) / write_throughput
        + (files_read + files_written) x per_file
        + partitions_written x per_partition
```

Each input:

| Input | Source | Meaning |
|---|---|---|
| `tasks` | Chunking of the strategy's write set. | Number of Spark tasks. Each pays `startup`. |
| `startup` | `startup_seconds_per_task` in the profile. | Fixed cost per task. |
| `bytes_read` | Metadata: for each task, the upstream partitions it needs (`read_requirements`), summed over tasks. | Reads are summed per task, so neighbouring tasks of a rolling window each count their overlap. |
| `read_throughput` | `read_throughput_bytes_per_second`. | Bytes per second. |
| `bytes_written` | Metadata: existing size of the write set. For new partitions, the average size of the existing partitions. | Output size. |
| `parallelism` | `parallelism`. | Cores that write in parallel. |
| `largest_partition` | Metadata: the biggest partition in the write set. For a new partition, the larger of the biggest existing one and the average. | The skew term. One partition is written by one core. |
| `write_throughput` | `write_throughput_bytes_per_second`. | Bytes per second. |
| `files_read`, `files_written` | Metadata. | Number of data files. |
| `per_file` | `seconds_per_file`. | Overhead per file. |
| `partitions_written` | Size of the strategy's write set. | Number of partitions. |
| `per_partition` | `seconds_per_partition`. | Overhead per partition. |

The `max` term means a large partition can dominate the write time even when the write set is small.

### History scaling

When the model has earlier runs, the duration is multiplied by a calibration ratio:

- Source rows: the last 5 `run_measurements` of that model, with `unscaled_seconds` greater than zero,
  from runs that had no injected fault.
- Ratio of each: `actual_seconds / unscaled_seconds`.

The estimate keeps its unscaled value in `unscaled_seconds`, so the next calibration uses the same
baseline.

## Choosing

Implemented in `_decide`:

1. Keep the valid strategies, in the order `SELECTIVE`, `RANGE`, `FULL`.
2. If only one is valid, use it.
3. If any valid strategy has no duration (a size is unknown), use the narrowest valid one.
4. Otherwise take the cheapest. Ties keep the narrower one.
5. Use the cheapest only if it is at least `safety_margin` cheaper than the narrowest valid strategy.
   Otherwise use the narrowest.

The margin is `safety_margin` in the profile, 0.2 for the laptop profile. A wider rewrite must save
20% to win. Its rationale is written into the plan.

## Sizes and durations: provenance

Each estimate records two labels.

| Field | Values in the code | Meaning |
|---|---|---|
| `size_provenance` | `metadata-derived` when an output size exists, otherwise `unknown` | Where the byte counts came from. |
| `duration_provenance` | `configured` when the formula ran; `measured` when history scaled it; `unknown` when no duration exists | Where the seconds came from. |

The values are the `Provenance` enum in `domain/estimation/facts.py`. `metadata-derived` is the
metadata label. The enum also defines `measured`, `configured` and `unknown`. Every estimate exposes
its notes as text.

Confidence per estimate (`_confidence` in `domain/planning/document.py`):

- `low`: no duration, or a new partition is in the write set.
- `high`: the duration was scaled by at least three measured runs of the model.
- `medium`: fewer measured runs, or only the configured profile.

## Profile values

From `config/resource-profiles/laptop.yaml`, version 1:

| Key | Value |
|---|---|
| `read_throughput_bytes_per_second` | 50,000,000 |
| `write_throughput_bytes_per_second` | 10,000,000 |
| `startup_seconds_per_task` | 1.0 |
| `seconds_per_file` | 0.01 |
| `seconds_per_partition` | 0.05 |
| `parallelism` | 4 |
| `safety_margin` | 0.2 |
| `max_partitions_per_task` | 31 |
| `max_ranges_per_task` | 10 |
| `hourly_rate` | null |
| `currency` | USD (used only when a rate is set) |

These are assumptions, not benchmarks. The file says so and labels them `configured`. Money is shown
only if `hourly_rate` is set: `cost = seconds / 3600 x hourly_rate`, in the plan totals.

The profile is read at API and worker start from `REFLOW_RESOURCE_PROFILE`. The API's
`/system/info` endpoint returns it.

## Worked example (illustrative)

The sizes below are invented for the arithmetic. They are not demo data or measurements.

Assume a model with 91 daily partitions, each 2,000,000 bytes in one file. A change affects 3 of
them, which are scattered. Use the laptop profile, and no history.

`SELECTIVE`: one task (3 partitions, 3 ranges, within the limits).

- read: 3 partitions = 6,000,000 bytes, 3 files
- write: 6,000,000 bytes, 3 files; largest partition 2,000,000 bytes

```
seconds = 1 x 1.0
        + 6,000,000 / 50,000,000                  = 0.12
        + max(6,000,000, 4 x 2,000,000) / 10,000,000 = 8,000,000 / 10,000,000 = 0.80
        + (3 + 3) x 0.01                          = 0.06
        + 3 x 0.05                                = 0.15
        = 2.13 s
```

`FULL`: one task that reads and writes all 91 partitions.

- read and write: 182,000,000 bytes, 91 + 91 files; largest partition 2,000,000 bytes

```
seconds = 1 x 1.0
        + 182,000,000 / 50,000,000                = 3.64
        + max(182,000,000, 8,000,000) / 10,000,000 = 18.20
        + (91 + 91) x 0.01                        = 1.82
        + 91 x 0.05                               = 4.55
        = 29.21 s
```

`SELECTIVE` (2.13 s) is cheaper than `FULL` (29.21 s), so `SELECTIVE` is valid and has the lower cost.
It is chosen. `RANGE` is not computed here: the hull of three scattered days spans more partitions,
and the example does not give its sizes.

## Related

- [IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md): which partitions are in each write set.
- [ADR-0007](adr/0007-read-set-write-set-and-cost.md): why read, write and rewrite are separate.
- [CORRECTNESS_CERTIFICATION.md](CORRECTNESS_CERTIFICATION.md): the certificate shows estimate against actual.
