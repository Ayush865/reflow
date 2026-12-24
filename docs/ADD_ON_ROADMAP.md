# Add-on roadmap

Add-ons come after the revised core works. Do not start one until the core acceptance criteria in `docs/PRD.md` pass. Source: `REVISED_PRODUCT_DIRECTION.md` section 15.

Each add-on names the existing extension point it would use, so no new plugin framework is needed.

| Add-on | Priority | What it does | Extension point it would use |
|---|---|---|---|
| dbt manifest importer | P1 | Reads dbt model and dependency metadata. Missing partition or join semantics must be declared as contracts. | Registry loader (`backend/src/reflow/registry/loader.py`) as a second source that emits the same manifest model |
| SQLGlot lineage suggestions | P1 | Suggests joins, filters and dependencies from supported SQL. An engineer must approve each one. | Manifest draft step; output is an unapproved contract draft, never an active edge |
| Airflow adapter | P1 | Triggers or monitors existing DAG tasks, or receives run callbacks. Airflow stays the orchestrator. | Run lifecycle API and the run state machine in `backend/src/reflow/execution/` |
| GitHub Actions check | P1 | Produces an impact report for model or contract changes in a pull request. | CLI plan command with machine-readable output |
| OpenLineage adapter | P2 | Imports run metadata to enrich observed lineage. | Registry as a read-only observed-lineage source, kept separate from declared contracts |
| Adaptive cost calibration | P2 | Uses measured runs to improve cost estimates. | Estimation inputs: the configured-throughput fallback and measured run records |
| Index maintenance advisor | P2 | Recommends a rebuild or refresh when index freshness or benefit drops. | Index status and freshness checks in the key-to-partition index module |
| Join coverage profiler | P2 | Measures unmatched, null and skewed keys, and key cardinality. | The index build step, which already reads the key columns |
| More join types | P3 | Adds many-to-many or bridge patterns with conservative semantics. | Contract rule types in the impact rules module; new types need their own semantics entry first |
| AWS benchmark profile | P3 | Optional S3 and EMR benchmark using the user's own credentials. | Resource profiles in `config/resource-profiles/` and the object-store settings |

## Rules for taking an add-on

- A new contract rule type needs an entry in `docs/IMPACT_SEMANTICS.md` and an Opus correctness review before code.
- Any importer that produces contracts must produce drafts that an engineer approves. It must not activate edges on its own.
- Each add-on needs its own tests and its own entry in `docs/DECISIONS.md`.
