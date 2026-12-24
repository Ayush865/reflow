# Demo walkthrough

This page walks through the seeded demo: start the stack, seed the data, then run five scenarios. Each
scenario has a make target that drives the API through `scripts/demo.sh`, the same operations a person
would do in the UI. Expected partition counts are from [IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md#worked-scenarios-default-demo-data).

Prerequisites: Docker, and the repository cloned. The first `make up` builds the MinIO image from
source, which takes a few minutes.

## Order matters

- Run `make seed` once, on an empty stack.
- Scenario **b** repairs `silver.orders` on 2026-10-10, which had refunds dropped by an older version of
  the orders job. The oracle recomputes the downstream history, so it also reports that older defect.
  A correction whose recomputation reaches `silver.orders`, such as a bronze correction, cannot
  certify until **b** has repaired 2026-10-10.
- Scenario **a** does not need **b** first. Its source is the customer dimension.
- Scenario **stale** appends late orders, which makes the key index stale. Scenario **fault** injects
  faults into two runs and then publishes a clean one.

## 1. Start the stack

```bash
make up
```

Runs `docker compose up --build --detach --wait` for `minio`, `postgres`, `nessie`, `api`, `worker`
and `frontend`. It copies `.env.example` to `.env` if there is none. Local ports, bound to 127.0.0.1:

| Service | Default port |
|---|---|
| UI (`frontend`) | 3400 |
| API | 8400 (`/api/v1`, docs at `/docs`) |
| Nessie | 19120 |
| MinIO API and console | 9400 and 9401 |
| Postgres | 5440 |

Check: `make health` runs `reflow health`, which reads the checks from `GET /api/v1/system/info`
and exits 1 if any is down.

## 2. Seed the demo

```bash
make seed
```

Runs `reflow demo seed`. It creates the demo tables on `main` with deterministic data: 91 days from
2026-09-01 to 2026-11-30, 100,000 orders and 5,000 customers by default. It fails if the tables already
exist. Use `make reset` to drop and recreate them. `make reset` is refused while a run is active.

Look for: `silver.orders` and the gold tables are listed with partitions in the UI and in
`reflow models`. Customer `C101` orders on exactly three dates: 2026-10-01, 2026-10-05 and 2026-10-20.

## 3. Scenario a: a customer moves region

```bash
make demo-a
```

Script steps (`scripts/demo.sh a`):

1. Upstream moves `C101` to Bengaluru. If `C101` is already there, it moves to Kolkata. The job
   returns a `DIMENSION_ATTRIBUTE_CORRECTION` on `silver.customers`, keyed by `customer_id`, changing
   `region`.
2. Plan the change.
3. Explain why 2026-10-25 is in `gold.customer_revenue_30d`.
4. Run it on a candidate branch, then run the checks.
5. Ask `Publish <run> to production? [y/N]`. Answer `y` to publish. Set `AUTO_PUBLISH=1` to skip the
   question.

In the UI, the same steps are: create a change on the customer key, plan it, open the plan, open a
downstream partition to see its explanation, start the run, open the run's checks, and publish once the
gate is open.

What to look for:

- Plan confidence `EXACT_WITHIN_CONTRACT`, because the key index is valid.
- Write set: `gold.daily_customer_revenue` rewrites 2026-10-01, 2026-10-05 and 2026-10-20. Three of 91.
- `gold.customer_revenue_30d` rewrites 49 partitions, from 2026-10-01 to 2026-11-18.
- `gold.monthly_region_revenue` rewrites 2026-10 only.
- Read set for the 30-day table starts 29 days before its first output, at 2026-09-02.
- Every check passes. The certificate says `CERTIFIED`.
- After publish, production's hash equals the candidate's.

## 4. Scenario b: one day of source data was wrong

```bash
make demo-b
```

Script steps: a `SOURCE_PARTITION_CORRECTION` on `silver.orders` for 2026-10-10, then run and publish
(the same publish question).

What to look for:

- `silver.orders`: 1 partition. `gold.daily_customer_revenue`: 1. `gold.customer_revenue_30d`: 30 partitions,
  from 2026-10-10 to 2026-11-08. `gold.monthly_region_revenue`: 2026-10.
- The 30-day table reads from 2026-09-11 to 2026-11-08, 59 days. It writes 30. The plan shows reads
  and writes separately.
- The run is certified and can be published.

## 5. Scenario c: the revenue formula changes

```bash
make demo-c
```

Script steps: a `TRANSFORMATION_LOGIC_CHANGE` on `gold.daily_customer_revenue` to logic version 2, which
subtracts a 2% processing fee. Then run and publish.

What to look for:

- `gold.daily_customer_revenue`: 91 partitions. `gold.customer_revenue_30d`: 91. `gold.monthly_region_revenue`: 3.
- The 30-day table also lists 2026-12-01 to 2026-12-29 as deferred. Those dates are after the data
  horizon, so nothing is written there.
- After publish, the model's logic timeline default is 2 (`GET /api/v1/models/gold.daily_customer_revenue`).
- The certificate's `logic` field records the logic timeline of each model.

## 6. Stale: late data and a stale key index

```bash
make demo-stale
```

Script steps:

1. Append late orders on an old date, which commits to `silver.orders`. The key index is now stale.
   The script prints `reflow index list`.
2. Make the same customer correction as in **a**, and plan it. The plan is `CONSERVATIVE`: every
   partition of each table is selected, 91, 91 and 3.
3. Rebuild the index with `reflow index rebuild silver.orders customer_id`, then plan again. The plan
   is narrow again, as in **a**.
4. Run the first, wide plan and publish it. The late orders were never propagated to the gold tables,
   so the narrow plan alone would fail certification. The wide plan repairs both. Publishing it needs
   its warnings acknowledged, which the script does.

What to look for:

- The first plan reports the key index as stale: its snapshot is not the table's current snapshot.
- After the rebuild, the index is `COMPLETE` and fresh in `reflow index list`.
- Confidence goes back to `EXACT_WITHIN_CONTRACT` after the rebuild.

## 7. Fault: sabotaged runs must not publish

```bash
make demo-fault
```

Script steps: plan a customer correction. Then, for each of `omit_partition` and `drop_row`:

1. Run it with that fault. Certification must fail.
2. Try to publish it. The publish must be refused.

Then run the same plan without a fault and publish it, with the usual question.

What to look for:

- Each faulted run ends `FAILED` with a failed certification check. `omit_partition` should fail
  `no_affected_partition_was_missed`. `drop_row` should fail `rewritten_partitions_match_reference`.
- Each publish is refused with `publish_gate_failed`.
- The clean run passes and publishes. Production's hash moves only once.

## Clean-up

| Command | Effect |
|---|---|
| `make down` | Stops the stack. Keeps its data volumes. |
| `make destroy` | Stops the stack and deletes all volumes: MinIO data, and the Postgres database that also holds Nessie's store. |
| `make reset` | Drops and recreates the demo tables. Keeps the stack running. |

## Related

- [API.md](API.md): the calls behind these scripts, with a curl version of scenario a.
- [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md): what each refusal means.
- [TESTING.md](TESTING.md): the automated versions of these scenarios.
