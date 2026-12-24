import { Link } from "react-router";
import { api } from "../../api/endpoints";
import type { Model, RunSummary } from "../../api/types";
import { ErrorNote, Empty, Hash, Loaded, Page, Panel, StateTag, Table, Verdict } from "../../components/ui";
import { useJob } from "../../components/useJob";
import { bytes, count, grainNoun, seconds, time } from "../../lib/format";
import { RECORDED } from "../../lib/recorded";
import { usePoll } from "../../lib/usePoll";
import Recordings from "./Recordings";
import Scenarios from "./Scenarios";

const ATTENTION = ["READY_TO_PUBLISH", "FAILED", "STALE", "RUNNING", "VALIDATING", "QUEUED"];

function Seed({ onSeeded }: { onSeeded: () => void }) {
  const job = useJob(onSeeded);
  return (
    <Panel title="No data yet">
      <p className="mb-2">
        The tables are empty. Seeding writes synthetic customers and orders and builds the key index. It takes a few
        minutes.
      </p>
      <ErrorNote error={job.error} />
      <button
        type="button"
        className="btn btn-primary"
        disabled={job.busy}
        onClick={() => job.start(() => api.demo("seed", {}))}
      >
        {job.busy ? "Seeding" : "Seed demo data"}
      </button>
      {job.status && <span className="text-dim ml-2">{job.status}</span>}
    </Panel>
  );
}

function Tables({ models }: { models: Model[] }) {
  return (
    <Panel title="Tables">
      <Table label="Tables" head={["Table", "Partitions", "Files", "Size", "Rows"]}>
        {models.map((m) => (
          <tr key={m.model_id}>
            <td>
              <Link to={`/tables/${m.model_id}`}>{m.model_id}</Link>
            </td>
            <td>
              {m.table
                ? `${count(m.table.partitions.count)} ${grainNoun(m.table.partitions.grain, m.table.partitions.count)}`
                : "not created"}
            </td>
            <td className="num">{count(m.table?.files)}</td>
            <td className="num">{bytes(m.table?.bytes)}</td>
            <td className="num">{count(m.table?.rows)}</td>
          </tr>
        ))}
      </Table>
    </Panel>
  );
}

function Recent({ published }: { published: RunSummary[] }) {
  const ids = published.map((r) => r.run_id);
  const state = usePoll(`measured/${ids.join()}`, (s) => Promise.all(ids.map((id) => api.run(id, s))));
  return (
    <Panel title="Recent measured runs" note="Published runs, measured during execution">
      <Loaded state={state}>
        {(runs) =>
          runs.length === 0 ? (
            <Empty>No published run yet.</Empty>
          ) : (
            <Table label="Recent measured runs" head={["Run", "Task time", "Bytes read", "Bytes written"]}>
              {runs.map((run) => {
                const sum = (key: "actual_seconds" | "actual_bytes_read" | "actual_bytes_written") =>
                  run.measurements.length && run.measurements.every((m) => m[key] != null)
                    ? run.measurements.reduce((n, m) => n + (m[key] as number), 0)
                    : null;
                return (
                  <tr key={run.run_id}>
                    <td>
                      <Link to={`/runs/${run.run_id}`}>
                        <code>{run.run_id}</code>
                      </Link>
                    </td>
                    <td>{seconds(sum("actual_seconds"))}</td>
                    <td>{bytes(sum("actual_bytes_read"))}</td>
                    <td>{bytes(sum("actual_bytes_written"))}</td>
                  </tr>
                );
              })}
            </Table>
          )
        }
      </Loaded>
    </Panel>
  );
}

export default function OverviewPage() {
  const models = usePoll("models", api.models);
  const system = usePoll("system", api.system, () => 10_000);
  const runs = usePoll(
    "overview-runs",
    (s) => api.runs(50, 0, undefined, s),
    () => 10_000,
  );
  const published = usePoll(
    "published",
    (s) => api.runs(5, 0, "PUBLISHED", s),
    () => 10_000,
  );
  const indexes = usePoll("indexes", api.indexes, () => 10_000);
  const demo = system.data?.demo_mode ?? false;
  const empty = models.data?.models.every((m) => !m.table?.files) ?? false;
  const worker = system.data?.checks.worker;
  const attention = runs.data?.items.filter((r) => ATTENTION.includes(r.state)) ?? [];
  const last = published.data?.items[0];

  return (
    <Page
      title="Overview"
      actions={
        !RECORDED && (
          <Link className="btn btn-primary" to="/changes/new">
            New change
          </Link>
        )
      }
    >
      {worker && !worker.ok && (
        <p role="status" className="border-warn rounded border border-l-4 bg-surface px-3 py-2">
          <strong>Worker is not running.</strong> Plans work; runs and demo actions stay queued. Worker {worker.detail}.
        </p>
      )}
      {empty &&
        (demo ? (
          <Seed onSeeded={models.reload} />
        ) : (
          <Panel title="No data yet">The registered tables are empty.</Panel>
        ))}
      {RECORDED ? <Recordings /> : !empty && <Scenarios demo={demo} />}

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Runs needing attention">
          <Loaded state={runs}>
            {() =>
              attention.length === 0 ? (
                <Empty>Nothing needs attention.</Empty>
              ) : (
                <ul className="space-y-2">
                  {attention.slice(0, 8).map((r) => (
                    <li key={r.run_id}>
                      <span className="mr-2">
                        <StateTag state={r.state} />
                      </span>
                      <Link to={`/runs/${r.run_id}`}>{r.reason}</Link>
                    </li>
                  ))}
                </ul>
              )
            }
          </Loaded>
        </Panel>
        <Panel title="Last publication">
          <Loaded state={published}>
            {() =>
              last ? (
                <div>
                  <Link to={`/runs/${last.run_id}`}>{last.reason}</Link>
                  <p className="text-dim">
                    {time(last.published_at)}, production <Hash value={last.published_hash} />
                  </p>
                </div>
              ) : (
                <Empty>Nothing has been published.</Empty>
              )
            }
          </Loaded>
        </Panel>
      </div>

      <Panel title="Key index freshness">
        <Loaded state={indexes}>
          {(list) => (
            <ul className="space-y-1">
              {list.map((i) => (
                <li key={`${i.model_id}/${i.columns.join()}`} className="flex flex-wrap items-center gap-2">
                  <Link to="/indexes">
                    {i.model_id} ({i.columns.join(", ")})
                  </Link>
                  <Verdict ok={i.current?.fresh ?? false} yes="Fresh" no="Not usable" />
                  <span className="text-dim">{i.current ? i.current.problem : "never built"}</span>
                </li>
              ))}
              {list.length === 0 && <li className="text-dim">No contract needs a key index.</li>}
            </ul>
          )}
        </Loaded>
      </Panel>

      {published.data && <Recent published={published.data.items} />}
      <Loaded state={models}>{(list) => <Tables models={list.models} />}</Loaded>
    </Page>
  );
}
