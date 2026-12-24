---
name: add-model
description: "Add or change a Reflow model, meaning a manifest in config/models/, its impact contracts, validation checks, and transform code in demo/reflow_demo/transforms/. Use when the user asks to add a table, a dependency, a contract, a check, or a logic version."
---

# Add or change a model

Read `docs/ARCHITECTURE.md` and `docs/IMPACT_SEMANTICS.md` first. Contracts are declared, never inferred
([ADR-0003](../../../docs/adr/0003-declared-contracts.md)).

1. **Manifest.** Edit or add a file in `config/models/*.yaml` (loaded by `backend/src/reflow/registry/loader.py`).
   The schema is `backend/src/reflow/registry/manifest.py`. Required parts:
   - `model_id` as `<layer>.<name>`, and `output_table` as `lakehouse.<namespace>.<table>`.
   - `kind`: `source` (never recomputed) or `transform` (needs `dependencies` and `logic_versions`).
   - `partition_type` and `partition_column` (both absent for an unpartitioned table), `primary_key`, `columns`.
   - One `dependencies` entry per upstream, each with a `contract` (`contract_id`, `version`, `effective_at`, `rule`, optional `columns_used`). Allowed rules are in `backend/src/reflow/domain/impact/rules.py`.
   - For `KEY_FILTERED_JOIN` or `KEY_FILTERED_JOIN_THEN_PARTITION`: the `via_model` must also be a direct dependency, and a key index is required.
   - Optional `validation` checks and `comparison_metrics`.
2. **Transform code.** Add `run(ctx: TransformContext) -> DataFrame` in `demo/reflow_demo/transforms/<module>.py`.
   Reference it as `logic_versions: {1: reflow_demo.transforms.<module>:run}`. The module prefix must be
   allowed (`REFLOW_ENTRYPOINT_PREFIXES`, default `reflow_demo.transforms.`). Read inputs only through `ctx.read`.
3. **Contracts and versions.**
   - A new contract starts at `version: 1`.
   - Changing a contract's content without raising `version` is refused by `Services.sync_registry`.
   - Editing transform code changes the registry fingerprint, so existing plans become stale. It does not by itself create a logic version. If the behaviour changes for data that is already published, add a new logic version through a `TRANSFORMATION_LOGIC_CHANGE` and keep the old function while any partition still uses it. The registry refuses a timeline that names an undeclared version ([ADR-0012](../../../docs/adr/0012-logic-timelines.md)).
4. **Load and check the manifests.**
   - `curl -s -X POST http://127.0.0.1:8400/api/v1/models/reload` re-reads `config/models/` and registers new contract versions. It returns 422 `invalid_manifest` on a bad file.
   - `curl -s http://127.0.0.1:8400/api/v1/lineage` shows the new edges.
   - `config/` is mounted read-only into `api` and `worker`, so YAML edits need no rebuild.
5. **Rebuild for transform code.** Code under `demo/` is copied into both images (`docker/api.Dockerfile` and `docker/worker.Dockerfile`), so both must be rebuilt:
   - `docker compose up --build --detach --wait api worker`
   - Changing only YAML does not need this step.
6. **Tests.**
   - Add unit tests next to the existing ones in `backend/tests/unit/` (for manifest rules, `test_registry.py`; for rules, `test_impact_rules.py`).
   - Run `make test` and `make lint`.
   - For Spark or contract behaviour, add an integration test and run `make test-integration`.
7. **Existing plans.** Plans made before the change are stale, because the registry fingerprint changes. Create new plans.
