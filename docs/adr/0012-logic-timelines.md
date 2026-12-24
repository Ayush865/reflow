# ADR-0012: Logic versions belong to partitions, not to models

Status: accepted. Date: 2026-12-24.

## Context
A formula change can be scoped: "the fee began on 20 November". Afterwards the table correctly holds two versions of the logic. A single "active version" would rebuild an old day with the new formula on the next correction, and the oracle would agree with it.

## Decision
Each transform model has a timeline: a default version plus ordered overrides over partition ranges. Execution and certification both resolve the version per partition. The timeline changes only when a run publishes, and it is part of the registry fingerprint, so older plans become stale.

## Options considered
- **One active version**: wrong as described.
- **Storing the version in a column of each table**: self-describing, but it changes every user table.

## Consequences and risks
Old versions of a transform must stay in the code for as long as any partition uses them. The registry refuses to load otherwise.

Enforced by `domain/logic.py`, `spark/context.py`; tests in `test_planner.py` and `test_scoped_logic_change_leaves_earlier_partitions_on_the_old_version`.
