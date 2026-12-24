# Reflow

Reflow finds out which partitions of a lakehouse a change made wrong, rebuilds only those, and proves the result before you publish it.

A customer was recorded in the wrong region. Which of your revenue partitions are wrong? Usually nobody knows, so either someone guesses a date range or everything is rebuilt. Reflow answers from an index of the actual data: this customer ordered on three days, so three daily partitions, 49 rolling 30-day partitions and one month are affected. It rebuilds those 53 on an isolated catalog branch, compares every partition of every affected table with an independent full recomputation, and publishes all tables in one step when you say so.

**[See how it works](https://reflow-swart.vercel.app/how-it-works.html)**, an interactive explanation, or [browse recorded runs](https://reflow-swart.vercel.app) without installing anything.

It is not an orchestrator. It has no schedules and does not run your regular loads.

## Try it

You need Docker with about 8 GB of memory, and `make`. Everything runs locally, for free, without any account.

```bash
make up
```

```bash
make seed
```

Then open <http://127.0.0.1:3400>. The first `make up` compiles MinIO and downloads Spark, which takes several minutes.

| Scenario | Command | Shows |
|---|---|---|
| A. A customer moves region | `make demo-a` | One key becomes 3 of 91 days, then 49 rolling windows and 1 month |
| B. One day of orders was wrong | `make demo-b` | Reading 59 days to write 30 |
| C. The revenue formula changes | `make demo-c` | All history, with logic versions kept per partition |
| Stale index | `make demo-stale` | Impact widens to everything instead of being underestimated |
| Sabotage | `make demo-fault` | A skipped partition and a dropped row are both caught, and publishing is refused |

The same scenarios start from the overview page. [DEMO_WALKTHROUGH.md](docs/DEMO_WALKTHROUGH.md) says what to look for in each.

`make down` stops the stack and keeps its data. `make destroy` deletes the data too.

## How it works

1. **Describe the change**: corrected keys, corrected partitions, late data, or new logic.
2. **Plan**, read-only. Each table declares how its partitions depend on its inputs: same day, a trailing window, a calendar month, a join on a key. Reflow follows these contracts through the dependency graph. For a join, a key-to-partition index says which fact partitions contain the changed keys. Every selected partition can explain itself.
3. **Choose a strategy** per table: selected partitions, a range, or the full table, whichever is estimated cheapest among the valid ones.
4. **Run** on a Nessie branch made from the exact production commit the plan was based on.
5. **Certify**. An oracle that never sees the plan or the index recomputes everything downstream in full, and compares row for row. A partition the plan missed shows up as a difference.
6. **Publish**, only on your action, only if the certificate is clean, and only if production is still at the same commit. All tables become visible at once.

If anything needed for an exact answer is missing or out of date, Reflow rebuilds more and says why.

## What it does not promise

- "Exact" means exact if the declared contracts are true. Reflow does not infer them from code. A contract that is too narrow is caught by certification, not by planning.
- Certification recomputes everything downstream, so it costs at least as much as a full rebuild. In the measurements it took longer than the rebuild itself. The selective plan saves writes to production and review effort, not total compute, as long as you certify every run.
- The oracle runs the same transform code, so it proves selection and execution, not that your business logic is right.
- Joins on equal keys are supported. Range joins, `AS OF` joins and others must be declared unsupported, and are then rebuilt in full.
- Any commit to production makes an open run stale. It has to be planned again.
- There is no login. The stack listens on localhost only, with development passwords. See [SECURITY.md](docs/SECURITY.md).

## Measurements

[BENCHMARK.md](docs/BENCHMARK.md) compares selective and full rebuilds of the same changes, with the hardware, data size and method. Repeat it with `python3 scripts/benchmark.py`.

## Built with

Spark 4.1, Iceberg 1.12, Nessie, MinIO, Postgres, FastAPI, React. Exact versions are in [COMPATIBILITY.md](docs/COMPATIBILITY.md).

## Development

You need [uv](https://docs.astral.sh/uv/). The frontend tools run in a Node 24 container.

| Command | Runs |
|---|---|
| `make check` | Lint, type checks and unit tests |
| `make test-integration` | Spark, Iceberg, Nessie and Postgres tests in a throwaway stack |
| `make e2e` | All scenarios over the HTTP API, including a killed worker, in a throwaway stack |

Transform code is part of the images, so run `make up` again after changing it.

The online version replays saved answers of the real API, because Vercel cannot run Spark. To renew it, run the demos on a fresh stack, then `python3 scripts/record.py > frontend/recording/recording.json` and `vercel deploy --prod`.

## Add your own tables

Put three files in a folder: `tables.yaml` (tables and how a change spreads between them), `steps.py` (one function per table) and a CSV file per source. [`examples/lemonade`](examples/lemonade) is a small complete example to copy.

```bash
make add-tables FROM=examples/lemonade
```

Edit the CSV file and run it again to correct the source; it prints which days changed. Then describe that change under New change in the UI. `make show TABLE=stand.monthly_total` prints the rows of a published table.

New days after the end of the data are late-arriving data. Give the range from the first day after the old end, including days without rows; otherwise certification fails, because rolling windows have output on those days too.

To change how a table is calculated, keep the old function and add a new one as the next number in `logic_versions`, then submit a transformation logic change. If you edit the old function, published tables no longer match it and certification blocks later runs.

[`site/start-here.html`](site/start-here.html) is a guide for beginners built on this example.

## Documentation

- [Impact semantics](docs/IMPACT_SEMANTICS.md): the rules, with worked examples
- [Key-to-partition index](docs/KEY_PARTITION_INDEX.md), [cost model](docs/COST_MODEL.md), [certification](docs/CORRECTNESS_CERTIFICATION.md)
- [Architecture](docs/ARCHITECTURE.md), [data model](docs/DATA_MODEL.md), [execution and recovery](docs/EXECUTION_AND_RECOVERY.md), [API](docs/API.md)
- [Decisions](docs/DECISIONS.md), [testing](docs/TESTING.md), [roadmap](docs/ADD_ON_ROADMAP.md)

MinIO is AGPL-3.0 software. Reflow builds it from its public source for local use only.
