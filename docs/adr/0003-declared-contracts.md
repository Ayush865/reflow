# ADR-0003: Declared impact contracts, never inferred ones

Status: accepted. Date: 2026-12-24.

## Context
Partition impact depends on what a transform does: a window, a join, a calendar bucket. Python and Spark code can do anything, so analyzing it can be wrong without anyone noticing. A missed partition is silent data corruption.

## Decision
Every edge declares a versioned contract from a closed set of rules (`SAME_PARTITION`, `ROLLING_WINDOW`, `CALENDAR_BUCKET`, `KEY_FILTERED_JOIN`, `KEY_FILTERED_JOIN_THEN_PARTITION`, `GLOBAL_DEPENDENCY`, `UNKNOWN_OR_UNSUPPORTED`). A plan is called `EXACT_WITHIN_CONTRACT`: exact *if the contract is true*. Changing a contract's content without raising its version is refused.

## Options considered
- **Parse the Spark logical plan**: works for simple SQL, fails silently for UDFs and driver-side logic.
- **Infer from column lineage**: finds the columns, not the time span they are read over.
- **Always rebuild everything**: safe, and the thing Reflow exists to avoid.

## Consequences and risks
Somebody has to write contracts, and can write a wrong one. That is why certification does not trust them ([ADR-0008](0008-correctness-oracle.md)): a contract that is too narrow produces a partition that differs from the reference, and blocks publishing.

Enforced by `domain/impact/rules.py`, `registry/loader.py`, `Services.sync_registry`; tests in `test_impact_rules.py` and `test_registry.py`.
