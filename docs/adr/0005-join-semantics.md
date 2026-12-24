# ADR-0005: Supported join-aware impact

Status: accepted. Date: 2026-12-24.

## Context
A corrected dimension row affects the outputs that joined to it. Different joins leak impact differently.

## Decision
Version 1 supports equi-joins between a changed table and a partitioned fact table that is also a dependency of the same model, on one or more columns of identical string, integer or date type. The impact is: changed keys → fact partitions containing them (index) → output partitions (the nested rule).

- **Inner and left joins from the fact** are covered. Output rows exist only where fact rows do.
- **A changed key that no fact contains** has no impact, and the plan says so.
- **A corrected key value**: both the old and the new key must be submitted.
- **Null keys** never match an equi-join, so submitting one is an error. Null fact keys are counted, not indexed.
- **Columns**: if a contract lists `columns_used` and the change names other columns only, there is no impact. Without that list, every column is assumed to matter.
- **Dimensions without history**: a correction applies to all dates, so an effective date is not used to narrow it.

Range joins, non-equi joins, right and full outer joins whose output keeps unmatched dimension rows, and `AS OF` joins must be declared `UNKNOWN_OR_UNSUPPORTED`.

## Options considered
Supporting range joins through interval indexes: useful for slowly changing dimensions, but a different index and a different proof. It is in the [roadmap](../ADD_ON_ROADMAP.md).

## Consequences and risks
Declaring the wrong join type is possible. Certification catches the result.

Enforced by `registry/loader.py` (`_check_edge`) and `domain/planning/planner.py` (`_resolve_keys`); tests in `test_planner.py`.
