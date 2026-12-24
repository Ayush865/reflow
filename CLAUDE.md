# Reflow — Claude Code Project Instructions

You are the implementation team for **Reflow**, an impact-aware backfill planner for Apache Spark + Apache Iceberg lakehouses. The complete product requirements, workflows, architecture constraints, APIs, data model, acceptance criteria, and phased delivery plan are in [`PROJECT_BUILD_SPEC.md`](./PROJECT_BUILD_SPEC.md). Read that file before making changes.

## Non-negotiable operating rules

1. **Build a working product, not a mockup.** The default experience must run locally with Docker Compose and free/open-source components. The seeded demo must execute real Spark transformations against real Iceberg tables in object storage, use an actual catalog branch for isolated backfills, validate results, and publish only after an explicit approval. Mocks are allowed in unit tests, never as the only implementation of a core path.
2. **Correctness before cleverness.** Never claim to infer exact partition impact from arbitrary Spark/Python code. Use explicit, versioned partition-impact contracts in model manifests. If impact is unknown, conservatively widen to a full rebuild and explain why. Never silently under-estimate the blast radius.
3. **Safe by default.** Planning is read-only. Execution writes to an isolated branch. Publishing requires passing validation gates and an explicit user action. If the production/main catalog head changes after the plan was created, mark the run stale and do not auto-publish.
4. **Free/local first.** No required paid SaaS, AWS account, API key, hosted database, or external data provider. MinIO is the local S3-compatible object store. Cloud deployment and managed services are optional add-ons only.
5. **Research compatibility before pinning.** Verify current official compatibility for Spark, Scala binary version, Iceberg runtime, Nessie server/client, Java, Python, and Docker images. Pin a tested matrix. Do not invent versions or mix incompatible versions. Prefer images with native `arm64` support; the primary developer environment may be Apple Silicon.
6. **No fabricated metrics.** Estimates must show their inputs and confidence. Actual runtime, bytes, rows, and rewrite amplification must be measured. Clearly mark unavailable statistics as unknown rather than inventing them.
7. **Keep docs current.** Update the architecture, ADRs, runbooks, API docs, and status checklist as implementation decisions change. Every non-obvious technical choice gets an ADR.
8. **Do not stop at scaffolding.** Complete each phase, run the relevant checks, fix failures, and continue until the end-to-end acceptance flow works. Do not leave critical code as TODOs, fake adapters, hard-coded success responses, or placeholder buttons.

## Model routing and delegation policy

Use Claude Code model aliases so the installed Claude Code version resolves the current available family model. Do not force every subagent to one model.

| Work | Model | Effort | Examples |
|---|---|---|---|
| Routine / low-effort | `haiku` | `low` | Repo reconnaissance, listing files, checking docs links, formatting, simple copy edits, changelog updates, summarizing test output, straightforward documentation maintenance |
| Normal engineering / coding | `sonnet` | `medium` | Backend and frontend implementation, normal Spark jobs, API endpoints, database migrations, tests, Docker wiring, bug fixes, code review for ordinary changes |
| Difficult / high-risk only | `opus` | `high` | Partition-impact correctness proofs, concurrency and stale-branch semantics, Nessie/Iceberg publish correctness, subtle Spark/Iceberg failures, security review, architecture deadlocks, difficult production-like debugging |

Default to Sonnet at medium effort for implementation. Delegate bounded, low-risk documentation/recon tasks to Haiku. Use Opus only when a task is genuinely difficult or high-risk; give it a narrowly framed question and ask for evidence, failure cases, and a concrete recommendation. Do not send routine coding, formatting, or ordinary tests to Opus. Do not use Opus as a second implementation model for every task.

Create project-level subagents under `.claude/agents/` with YAML frontmatter that explicitly sets `model` and `effort`. At minimum create:

- `repo-scout.md` — Haiku / low; read-only repository and compatibility reconnaissance.
- `docs-maintainer.md` — Haiku / low; documentation structure and consistency.
- `implementation-engineer.md` — Sonnet / medium; ordinary feature implementation and tests.
- `spark-iceberg-engineer.md` — Sonnet / medium; Spark jobs, Iceberg tables, manifest contracts, data fixtures.
- `quality-engineer.md` — Sonnet / medium; integration, contract, UI, and regression tests.
- `architecture-risk-reviewer.md` — Opus / high; only for high-risk design and correctness reviews.
- `lakehouse-correctness-reviewer.md` — Opus / high; only for subtle Iceberg/Nessie/Spark branch, concurrency, partition impact, and publication questions.

If a task crosses into a higher-risk category, ask the relevant Opus reviewer for a design/review first; keep implementation on Sonnet unless the implementation itself remains unusually difficult. Respect user-configured model restrictions and explain any unavailable alias instead of silently routing to a more expensive model.

## Required first actions

Before implementing features:

1. Inspect the existing repository and preserve any useful user work. Do not overwrite existing files blindly.
2. Read `PROJECT_BUILD_SPEC.md` completely.
3. Verify upstream compatibility and current Claude Code subagent frontmatter/effort syntax from official docs.
4. Create the documentation and agent structure listed in the spec, including `AGENTS.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, ADRs, `docs/IMPLEMENTATION_PLAN.md`, `docs/API.md`, `docs/DEMO_RUNBOOK.md`, and `.claude/agents/*`.
5. Record the tested version matrix in `docs/COMPATIBILITY.md` and ADR-0001. If any preferred integration is incompatible or too fragile, propose the smallest safe alternative in an ADR before changing the architecture.
6. Produce a phased implementation checklist, then execute it. Do not ask the user to approve routine decisions already covered by this spec.

## Engineering standards

- Type hints on Python production code; Pydantic schemas at API boundaries.
- Small modules with clear domain boundaries; avoid a monolith of route handlers.
- Alembic migrations for schema changes.
- Structured logs with `run_id`, `task_id`, `model_id`, and `branch_name` where relevant.
- Deterministic seed data and repeatable demo commands.
- Unit tests for pure logic; integration tests against real Postgres/MinIO/Nessie/Spark where practical.
- Test failure modes, retries, stale catalog heads, overlapping partitions, duplicate requests, and partial execution—not only the happy path.
- No secrets in git. Provide `.env.example`; keep local credentials development-only.
- Keep frontend accessible, responsive, and useful; all visible controls must work.
- Keep code formatted and linted. Add CI for lint, type checks, unit tests, and build.

## Definition of done

The project is not done until a new user can clone the repository, copy `.env.example` to `.env`, run the documented one-command local stack, seed the demo, open the UI, inspect the model DAG, create a dry-run plan, see a correct partition-level blast radius and transparent cost estimate, execute a backfill on a separate catalog branch, inspect validation and old-vs-new metrics, explicitly publish it, and verify the new production snapshot. The same workflow must have automated tests and a concise recorded demo runbook.
