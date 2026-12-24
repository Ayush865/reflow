# Execution and recovery

This page describes how an approved plan becomes a published commit, and what happens when something
fails. Design reasons are in [ADR-0009](adr/0009-isolation-and-publish.md) (branch and publish),
[ADR-0010](adr/0010-conservative-fallback.md) (fallback) and
[ADR-0011](adr/0011-durable-queue-in-postgres.md) (queue).

Code: `backend/src/reflow/services/runs.py` (lifecycle, publish), `domain/runs/states.py` (transitions),
`execution/executor.py` (the run), `execution/queue.py` (jobs and leases), `worker/main.py` (worker loop).

## Run states

Source: `RunState` and `TRANSITIONS` in `domain/runs/states.py`. Any other transition raises
`invalid_state_transition`.

| From | Allowed next states |
|---|---|
| `CREATED` | `PLANNED` |
| `PLANNED` | `APPROVED`, `REJECTED` |
| `APPROVED` | `QUEUED` |
| `QUEUED` | `RUNNING`, `CANCELLED`, `FAILED`, `STALE` |
| `RUNNING` | `VALIDATING`, `FAILED`, `CANCELLED`, `STALE` |
| `VALIDATING` | `READY_TO_PUBLISH`, `FAILED`, `CANCELLED`, `STALE` |
| `READY_TO_PUBLISH` | `PUBLISHED`, `STALE`, `REJECTED` |
| `FAILED` | `QUEUED` (retry, only when the recorded error is retryable) |
| `PUBLISHED`, `CANCELLED`, `STALE`, `REJECTED` | none |

`create_run` moves a run through `PLANNED`, `APPROVED` and `QUEUED` in one transaction. A run is
"active" (`ACTIVE` in the code) in `CREATED`, `PLANNED`, `APPROVED`, `QUEUED`, `RUNNING`, `VALIDATING`
and `READY_TO_PUBLISH`. Only active runs are covered by the one-run-per-plan index.

`services/runs.py` treats `PUBLISHED`, `FAILED`, `CANCELLED`, `STALE` and `REJECTED` as terminal for
its own purposes, such as setting `finished_at` and branch cleanup. `FAILED` still has one exit, the
retry.

## Leases and fencing

- **Claim.** A worker takes the oldest job that is `QUEUED` and available, or `RUNNING` with an expired
  lease. The claim uses `FOR UPDATE SKIP LOCKED`, increments `attempts`, increments `lease_epoch`, and
  sets the lease to expire 30 seconds later (`REFLOW_LEASE_SECONDS`).
- **Renewal.** A separate thread renews the lease every 5 seconds (`REFLOW_HEARTBEAT_SECONDS`). A
  renewal matches on job, epoch and `RUNNING`. If it matches nothing, the job was taken over, and the
  worker raises `lease_lost`.
- **Local grace.** If the worker has not renewed for 80% of the lease (24 seconds), its own checks
  fail with `lease_lost`, even without a database error.
- **Fencing.** Before any write that records progress, the executor calls `JobQueue.fence`. That locks
  the job row and checks the epoch and `RUNNING`. An old worker cannot record anything.
- **Limit.** `REFLOW_MAX_JOB_ATTEMPTS` (default 3) is the number of claims, including the first. A job
  claimed a fourth time fails with "Gave up". `ADR-0011` says "retried up to three times". The code
  allows three attempts in total, which is two retries.

A fenced-out worker may still have a Spark write in flight. Before certification, that write is
harmless: tasks overwrite fixed partitions on the candidate branch. After certification, the branch
head changes and the publish gate refuses, because the head no longer matches the certified commit.

## Retries and failure classes

`describe_failure` in `worker/main.py` classifies each failure.

- A `ReflowError` carries its own `retryable` flag. `InfrastructureError` is retryable. Others are not.
- Other exceptions are transient if they are database or connection errors, or if their text contains
  one of the JVM markers in `TRANSIENT` (for example `ConnectException`, `Connection refused`,
  `SdkClientException`). Transient ones get the code `infrastructure_error`. Everything else gets
  `spark_job_error` and is not retried.

Retryable failure with attempts left: the job returns to `QUEUED` after `2^attempts` seconds. The run
stays `RUNNING`. On the next claim, `_start` resumes it, and tasks already `SUCCEEDED` are skipped.

Final failure: the job becomes `FAILED`, and in the same transaction the run becomes `FAILED` with the
error. A non-retryable error is final at once.

`POST /runs/{id}/retry` requeues a `FAILED` run only if its error is retryable. For a non-transient
error the API answers 409 and asks for a new plan.

## Cancellation

- **Queued.** `cancel` moves the run to `CANCELLED` at once.
- **Running or validating.** The request sets `cancel_requested`. The executor checks the flag at the
  next boundary, between tasks and between certification steps. It then moves to `CANCELLED`, records
  a certificate, and logs "Production was not touched."
- **Anything else** (including `READY_TO_PUBLISH`) answers 409 `invalid_state_transition`.

A task already writing runs to the end of that task.

## Stale handling

A run is stale when production no longer equals the plan's base hash. It is checked at three points.

1. **Approval** (`create_run`). If `main` is not at the base, the request fails with 409
   `stale_main_head`. If the registry fingerprint changed, it fails with 409 `conflict`.
2. **During execution** (`_boundary`, before each task and each certification step). If `main` moved,
   the run becomes `STALE` with `stale_main_head` and a certificate is issued.
3. **At publish** (`publish_run`). If the catalog refuses the move because `main` is no longer at the
   base, the run becomes `STALE` and the request fails with 409 `stale_main_head`.

Replanning (`POST /runs/{id}/replan`) makes a new immutable plan for the same change, against current
production, with `supersedes` pointing to the old plan. It is allowed for `STALE`, `FAILED`,
`CANCELLED` and `REJECTED` runs, and for a `READY_TO_PUBLISH` run whose production moved, which
becomes `STALE`.

## Publish gate

`POST /runs/{id}/publish` takes a row lock on the run, then checks. Every check is on the server.

1. A `PUBLISHED` run returns itself, so repeating the call is safe.
2. The run must be `READY_TO_PUBLISH`. Otherwise: 409 `publish_gate_failed`.
3. Blockers (`publish_blockers`): no certification check, a failed `BLOCKER`, a failed `WARNING` if
   `REFLOW_WARNINGS_BLOCK_PUBLISH` is true, or warnings not acknowledged. Acknowledgement is the
   `acknowledge_warnings` field in the request body.
4. If `main` is already at the candidate, or already contains it, the catalog move is skipped. This is
   the recovery path.
5. Otherwise the models, contracts, transform code and logic versions must be those of the plan. If
   not, the run becomes `STALE`. The candidate branch head must still equal the certified hash. Then the catalog assign
   moves `main` from the base to the candidate. Nessie answers 409 if `main` moved. That makes the run
   `STALE`.
6. On success the run becomes `PUBLISHED`. The logic timeline advances for the models whose logic
   version changed. A `build_index` job is queued for each key index on a rewritten model. The
   certificate is reissued.

Why an assign and not a merge: [ADR-0009](adr/0009-isolation-and-publish.md).

## What happens if

| Event | What happens |
|---|---|
| Worker killed during a task | Its lease expires within 30 seconds. Another worker, or a restarted one, claims the job and resumes. Finished tasks are kept. The interrupted task is run again as the same overwrite. Nothing is published. |
| Worker killed after certification, before publish | The run stays `READY_TO_PUBLISH`. Publish works if the candidate branch and `main` still match the certified and base hashes. |
| API killed, or Nessie times out, during publish | If the catalog move happened, a new publish finds the candidate in `main`'s history and only finishes the records. Until then planning, rejecting and replanning are refused with 409, because the recorded logic versions are behind production. If the move did not happen, the run is still ready and publish can be called again. |
| API restarted | State and jobs are in Postgres, so nothing is lost. Running jobs are not affected. The API reads the manifests again at startup. |
| Postgres down | The API answers 503 `infrastructure_error`, and `/health/ready` reports the database as failed. The worker cannot claim jobs. A running worker cannot renew its lease, and after 24 seconds it stops writing (`lease_lost`). The job is reclaimed once its lease expires and the database is back. |
| Nessie down | The request path answers 503 `infrastructure_error`. In a job, the failure is retryable and the job is retried, up to the attempt limit. |
| Production moved after the plan | Approval is refused with `stale_main_head`. If it moves during the run, the run becomes `STALE`. If it moves before publish, the publish fails with `stale_main_head` and the run is `STALE`. Replan to continue. |
| Duplicate click on "run" | With the same `Idempotency-Key`, the same run is returned with 200 instead of 202. Without a key, the active-run index refuses a second active run of the same plan with 409 `conflict` and the id of the existing run. |
| Duplicate click on "publish" | The second call returns the published run. |
| Injected fault | Certification fails, the run becomes `FAILED`, and publish is refused by the gate. |

## Branch cleanup

When idle, at most once an hour, the worker deletes candidate branches of terminal runs whose
`finished_at` is older than `REFLOW_CANDIDATE_RETENTION_DAYS` (7 by default). The delete uses the
branch's current hash as the expected value. This includes branches of published runs. Their commits
stay in `main`'s history. Retrying a failed run after its branch was deleted repeats all its tasks.

## Related

- [API.md](API.md): the endpoints behind these states, and the error codes.
- [CORRECTNESS_CERTIFICATION.md](CORRECTNESS_CERTIFICATION.md): what certification checks.
- [DEMO_WALKTHROUGH.md](DEMO_WALKTHROUGH.md): the stale and fault scenarios.
