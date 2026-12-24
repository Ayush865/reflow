---
paths:
  - "demo/**"
  - "config/models/**"
  - "backend/src/reflow/spark/**"
  - "backend/src/reflow/catalog/**"
  - "backend/src/reflow/execution/**"
  - "backend/src/reflow/index/**"
  - "backend/src/reflow/certification/**"
---

# Data-platform rules (Reflow)

- Writes replace whole planned partitions with static `overwrite(filter)`. Never dynamic partition overwrite.
- A retry rewrites the same planned partitions. Never append on retry.
- Write to the isolated candidate branch only. Never write to `main` except through the publish step.
- Publish is a Nessie assign compare-and-swap on the recorded base hash. Not a merge, and never an unconditional set.
- Stale or missing base hash: refuse to publish and mark the run stale.
- Every new impact edge needs an explicit contract in the model manifest, with a version. No edge is inferred from code.
- Unknown or unsupported semantics widen to a conservative set and say so. Never narrow impact using a stale or invalid key index.
- Entrypoints are allow-listed in `config/models/`. Do not let a manifest or request name an arbitrary module or callable.
- SQL expressions in manifests are trusted repository code. Review them like code.
- Read sets and write sets are separate fields everywhere. A rolling window reads more than it writes.
- Empty recompute output for a planned partition clears that partition. It does not leave the old data.
- Demo data is deterministic: fixed seed, fixed date range, and a documented expected partition set per scenario.
- Use the stated date convention: day partitions are calendar dates with no timezone conversion; weeks start Monday.
- Record measured bytes, rows and runtime from the run. Do not estimate them into the measured field.
- Destructive reset of tables or branches needs an explicit flag and must not run from a default command.
- Pin Spark, Scala, Iceberg, Nessie, Java and Python versions together in `docs/COMPATIBILITY.md`. Do not mix them.
- Any change to these paths needs a test that would fail if the rule were broken.
