# ADR-0010: When unsure, rebuild more and say why

Status: accepted. Date: 2026-12-24.

## Context
Rebuilding too much costs money. Rebuilding too little leaves wrong data that looks repaired. The two are not equally bad.

## Decision
Whenever a fact needed for an exact answer is missing, the affected edge widens to every known partition, the plan becomes `CONSERVATIVE`, and the reason is shown. This applies to missing, incomplete, failed or stale indexes; changed partition specs or key types; key corrections on a table that is itself recomputed; unknown rules; unsupported grains; and unevaluable logic scopes. Once an edge is inexact, narrower strategies are not offered for that model.

An expansion above the partition limit becomes a full refresh. It is never truncated.

A conservative plan needs its warnings acknowledged before publishing. Users can also request conservative mode outright.

## Options considered
- **Refuse to plan**: safe, but it leaves the user without a way forward.
- **Use a slightly stale index with a warning**: exactly the silent under-estimate this project must never make.

## Consequences and risks
Frequent commits to a fact table mean frequent fallbacks until its index is rebuilt.

Enforced by `domain/impact/rules.py` (`widen`), `domain/index.py` (`index_problem`), `domain/planning/planner.py`; tests in `test_planner.py`, `test_optimizer.py` and `integration/test_index.py`.
