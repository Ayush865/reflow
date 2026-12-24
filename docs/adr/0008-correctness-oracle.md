# ADR-0008: Certify against an independent full recomputation

Status: accepted. Date: 2026-12-24.

## Context
Checks such as "no nulls" pass on a perfectly plausible, wrong backfill. The dangerous bug is a partition that should have been rebuilt and was not, and a check that only looks at rebuilt partitions cannot see it.

## Decision
After execution, the oracle recomputes every transform downstream of the change over complete inputs at the base hash. It knows the change itself, the dependency graph and the logic versions. It does not look at the plan, the contracts' partition rules or any key index.

It then compares **every partition of every such table**, as multisets: nulls equal nulls, duplicates count, column order does not matter. A difference inside the plan means the execution is wrong. A difference outside means the plan missed something, or production already had an uncorrected problem there. Both block.

Separately, partitions outside the plan must still reference the very same data files as production.

## Options considered
- **Compare only rebuilt partitions**: cheaper, and blind to the bug that matters.
- **Row counts or checksums alone**: cheap, but they cannot say what differs. Digests are recorded in the certificate next to the full comparison.
- **`EXCEPT` in both directions**: drops duplicate counts.
- **Sampling**: right for very large tables, but then it is an estimate and must not be called certification.

## Consequences and risks
Certification costs about as much as the full rebuild that the selective plan avoided. Reflow says so. What is saved is the rewriting of production and the review of unrelated partitions, not the total compute. For large tables this would run on a sample, or only when contracts change.

The oracle runs the same transform code as the executor, so it proves selection and execution, not business logic. A bug in a transform is reproduced faithfully by both.

Enforced by `certification/oracle.py`, `certification/checks.py`; tests in `integration/test_oracle.py` and the fault-injection tests in `integration/test_runs.py`.
