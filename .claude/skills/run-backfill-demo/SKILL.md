---
name: run-backfill-demo
description: "Run the guided Reflow backfill demo (seed, scenarios a, b, c, stale and fault), or drive the same flow with the reflow CLI. Use when the user asks to run, show or reproduce a demo scenario, or to plan, run, check or publish a backfill locally."
---

# Run the backfill demo

Prerequisite: the stack is up (see the `verify-local-stack` skill).

1. Seed once on an empty stack: `make seed`. It fails if the demo tables exist. Use `make reset` to recreate them. `make reset` is refused while a run is active. Do not run `make destroy` unless the user asks for it, since it deletes all volumes.
2. Run one scenario. Each target runs `scripts/demo.sh`:
   - `make demo-a`: customer moves region. Expect 3 daily, 49 rolling and 1 monthly partitions, all certified.
   - `make demo-b`: 2026-10-10 source repair. Expect 1 silver, 1 daily, 30 rolling and 1 monthly partition.
   - `make demo-c`: logic version 2. Expect 91, 91 and 3 partitions.
   - `make demo-stale`: late orders make the key index stale, so the plan is conservative (91, 91, 3). A rebuild narrows it again.
   - `make demo-fault`: two sabotaged runs must fail certification and be refused at publish. Then a clean run publishes.
   - Each publish asks `[y/N]`. Set `AUTO_PUBLISH=1` in the environment to answer yes without asking.
3. Order matters. Run `demo-b` before any change whose recomputation reaches `silver.orders`, such as a bronze correction. Otherwise the oracle reports the 2026-10-10 defect. See `docs/DEMO_WALKTHROUGH.md`.
4. To drive it by hand, run these inside the API container:
   - `docker compose exec -T api reflow demo correct-customer --region Bengaluru` (prints the change request)
   - `docker compose exec -T api reflow change <file-or-->` (JSON on stdin with `-`)
   - `docker compose exec -T api reflow plan <change_id>` and `reflow explain <plan_id> <model> <date>`
   - `docker compose exec -T api reflow run <plan_id>` (add `--fault omit_partition` or `drop_row` only for demos)
   - `docker compose exec -T api reflow checks <run_id>`
   - `docker compose exec -T api reflow publish <run_id>`
   - `docker compose exec -T api reflow certificate <run_id>`
5. Check the outcome from the output, not from the exit code alone: a run state of `READY_TO_PUBLISH` or `PUBLISHED`, a `CERTIFIED` certificate, and the partition counts above. A faulted run must end `FAILED`, and its publish must be refused with `publish_gate_failed`.
6. Report what ran, the run ids, and any scenario whose counts differed from the expected ones.
