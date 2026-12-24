# ADR-0007: Read sets, write sets and strategy selection

Status: accepted. Date: 2026-12-24. Covers required topics 5 and 6.

## Context
Three different things are easily confused: rows whose value changes, partitions that must be replaced, and partitions that must be read to do it. Iceberg replaces files, so a partition is rebuilt whole or not at all.

## Decision
A plan keeps these apart for every model:

- **contract**: partitions the change may affect, including ones that do not exist yet;
- **write**: the part of it that must be rebuilt;
- **rewrite**: what the chosen strategy will replace, always a superset of *write*;
- **reads**: complete inputs for complete output partitions. For a 30-day window this reaches back 29 days before the first output.

One corrected customer on three days therefore rebuilds three complete daily partitions, for all customers.

The optimizer compares `SELECTIVE`, `RANGE` and `FULL` with one published formula ([COST_MODEL.md](../COST_MODEL.md)) over the exact tasks the executor would run. Invalid strategies cannot win. A wider strategy must beat the narrowest valid one by a safety margin (20%). If any size is unknown, the narrowest valid strategy is used.

Scattered partitions share a task, up to a limit on separate date runs. That limit keeps the overwrite predicate short, and it is the reason a range can win.

## Options considered
- **Row-level `MERGE`**: fewer bytes for a single customer, but aggregates have to be recomputed from all their rows anyway, and a merge can leave a partition half right.
- **One task per contiguous range**: simpler, and it was the first version. It charged a Spark job per date and made ranges look better than they are.
- **A learned model**: cannot be explained, and has nothing to learn from.

## Consequences and risks
Throughput numbers start as configured assumptions and are labelled so. Later estimates are scaled by the median actual/estimated ratio of that model's last five runs.

Enforced by `domain/estimation/optimizer.py`, `domain/planning/document.py`; tests in `test_optimizer.py`, `test_document.py`.
