# Benchmark

What selective recomputation saves on the demo data, and what it does not.

## Result

Measured on 2026-12-24. Median of 3 runs each. Brackets hold the fastest and slowest run.

| Change | Mode | Partitions | Rows changed | Rows written | MB read | MB written | Seconds | Estimated seconds |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Orders of 2026-10-10 corrected | selective | 33 | 2,760 | 151,683 | 1.13 | 1.87 | 2.8 (2.7 to 3.1) | 3.0 |
| Orders of 2026-10-10 corrected | full | 186 | 2,760 | 517,396 | 4.20 | 6.31 | 5.7 (5.4 to 6.0) | 7.5 |
| Customer C101 changes region | selective | 53 | 54 | 247,236 | 1.68 | 3.04 | 5.1 (4.8 to 5.4) | 3.2 |
| Customer C101 changes region | full | 185 | 54 | 516,333 | 4.16 | 6.28 | 6.0 (5.0 to 6.3) | 6.4 |

How to read it:

- **Data volume is where the saving is certain.** Selective wrote 29% (orders) and 48% (customer) of
  the rows that a full rebuild wrote.
- **Time saves less.** The orders correction took about half as long. For the customer correction the
  ranges overlap, so these runs do not show a time saving. At a few megabytes, Spark's fixed cost for
  each job outweighs the data.
- **Most rewritten rows did not change.** The customer correction changed 54 rows and rewrote 247,236,
  because Reflow replaces whole partitions and each day of the 30-day table repeats most customers.
- **Estimates were off by up to 38%.** The largest miss is the selective customer rebuild: 3.2 seconds
  estimated, 5.1 measured.

## What the seconds leave out

They cover rebuilding only. Before a run can be published, certification recomputes every downstream
table in full, whichever mode was used. In a run of demo A on the same machine the rebuild took about 4
seconds and the checks about 11. So on this data, **a certified selective run costs more compute than
an uncertified full rebuild**. What it buys is evidence that nothing was missed.

These numbers say nothing about larger data or a cluster. Neither was measured.

## Setup

| | |
|---|---|
| Hardware | Apple M4, 16 GB memory |
| Docker | 10 CPUs, 8 GB memory, native arm64 images |
| Spark | 4.1.4, `local[4]`, 2 GB driver, one long-lived session |
| Storage | Iceberg 1.12.0 on MinIO, Nessie 0.110.2, all on the same machine |
| Data | 100,000 orders, 5,000 customers, 91 days, seed 42 |
| Estimates | `config/resource-profiles/laptop.yaml`, calibrated by earlier runs on the same stack |

## Method

`scripts/benchmark.py` uses only the public API.

1. Each change is planned twice: normally, and in conservative mode, which rebuilds every partition of
   the downstream tables.
2. The modes alternate, so that a warm or slow phase does not favour one of them.
3. Every run must pass certification, or the benchmark stops. It is then rejected, so each run starts
   from the same production state.
4. Rows, bytes and seconds are the ones that Reflow recorded for its rebuild tasks.

Three runs are enough to show the spread, not for a statistical claim. An earlier run was discarded
because other checks ran on the machine at the same time.

To repeat it on fresh data, with nothing else running:

```bash
make reset
```

```bash
python3 scripts/benchmark.py 3
```
