# Agents for Reflow

This file defines who does what when building Reflow. `CLAUDE.md` holds the non-negotiable rules; this file says how work is divided. Sources of truth, highest first: `REVISED_PRODUCT_DIRECTION.md`, `PROJECT_BUILD_SPEC.md`, `CLAUDE.md`, then `docs/IMPACT_SEMANTICS.md` and `docs/IMPLEMENTATION_PLAN.md`.

## Lead agent

The lead (the main Claude Code session) owns the plan, the phase checklist, the final decision on what is done, and the handoffs. The lead:

- keeps the phase checklist in `docs/IMPLEMENTATION_PLAN.md` current;
- decides which subagent gets a task and writes the brief with the goal, what is already ruled out, and the files to read;
- keeps small, sequential edits in the main context;
- verifies subagent claims by reading the output before reporting them upward.

## Model routing

Follows the table in `CLAUDE.md`. Subagent definitions set `model` and `effort` explicitly.

| Agent | Model | Effort | Use for |
|---|---|---|---|
| `repo-scout` | haiku | low | Read-only lookup, version checks against official sources |
| `docs-maintainer` | haiku | low | Doc structure, links, ADR index, wording |
| `implementation-engineer` | sonnet | medium | Backend API, CLI, registry, planner wiring, migrations, unit tests |
| `spark-iceberg-engineer` | sonnet | medium | Spark jobs, Iceberg writes, Nessie branch code, index build, demo data |
| `quality-engineer` | sonnet | medium | Unit, integration, e2e, contract and frontend tests |
| `architecture-risk-reviewer` | opus | high | High-risk design and security review only |
| `lakehouse-correctness-reviewer` | opus | high | Partition impact, index validity, publish and stale-head questions only |

Do not send routine coding, formatting, or ordinary tests to Opus. Do not use Opus as a second implementation model.

## Ownership boundaries

| Area | Owner | Notes |
|---|---|---|
| `backend/src/reflow/domain/`, `api/`, `cli/`, `registry/`, `persistence/`, `audit/` | implementation-engineer | Planner stays pure |
| `backend/src/reflow/spark/`, `catalog/`, `execution/` | spark-iceberg-engineer | Writes and publish path |
| `demo/**`, `config/models/**` | spark-iceberg-engineer | Deterministic data and contracts |
| `backend/tests/**`, `frontend/tests/**` | quality-engineer | Never weakens an assertion |
| `frontend/**` | implementation-engineer (or the lead) | Follows `.claude/rules/frontend.md` |
| `docs/**`, `docs/**`, `AGENTS.md`, `README.md` | docs-maintainer | Semantics changes need the correctness reviewer first |

## Delegate or keep in the main context

Delegate when the task reads across many files, is bounded, and needs only a conclusion back (recon, version checks, doc sweeps, test writing for a finished feature). Keep in the main context when the change is a few lines, when it crosses ownership boundaries, or when the decision itself is the work.

## Opus review is required before

- changing any rule in `docs/IMPACT_SEMANTICS.md`, or code that implements it;
- changing read/write set calculation, index validity checks, or the stale-index fallback;
- changing overwrite, retry, branch, publish, assign compare-and-swap, or lease/fencing behaviour;
- changing trust boundaries (binding address, entrypoint allow-list, destructive flags);
- choosing or changing a pinned version in the compatibility matrix after a failed integration test.

Give the reviewer one narrow question, the file paths, and the scenario to trace. Ask for evidence with `path:line`, failure cases, and one recommendation.

## Handoffs

- Every subagent returns: files changed, commands run with their output summary, and open questions.
- The receiving agent re-reads changed files before building on them.
- No two agents edit the same file in parallel. If a task needs both, run them in sequence.
- A reviewer never edits. Its output is a verdict and evidence; the owner makes the change.

## Done means

A task is done only when:

1. the relevant tests exist and were run, with the command and summary line recorded;
2. failure-mode tests exist for any state change (retry, stale head, duplicate, invalid input);
3. lint and type checks pass for the touched language;
4. docs that describe the changed behaviour were updated by `docs-maintainer` or by the owner;
5. any non-obvious technical choice has an ADR in `docs/`;
6. for demo-path work, the demo command was run and its output is attached to the report.

Do not report a feature as working on the basis of a plan, a mock, or a passing unit test alone when the feature is an end-to-end path. Say which level of evidence exists.
