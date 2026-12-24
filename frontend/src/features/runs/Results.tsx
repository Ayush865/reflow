import { useState } from "react";
import { api } from "../../api/endpoints";
import type { DiffRow, Measurement, Run } from "../../api/types";
import { Empty, Loaded, Pager, Panel, Table } from "../../components/ui";
import { RECORDED } from "../../lib/recorded";
import { delta } from "../../lib/decimal";
import { bytes, count, seconds, sentence } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";
import { isActive } from "./runState";

export function Measurements({ measurements }: { measurements: Measurement[] }) {
  return (
    <Panel title="Estimate and actual" note="Actuals are measured during the run">
      {measurements.length === 0 ? (
        <Empty>Nothing measured yet.</Empty>
      ) : (
        <Table
          label="Estimate and actual"
          head={[
            "Model",
            "Strategy",
            "Time est.",
            "Time actual",
            "Read est.",
            "Read actual",
            "Written est.",
            "Written actual",
            "Rows written",
          ]}
        >
          {measurements.map((m) => (
            <tr key={m.model_id}>
              <td>{m.model_id}</td>
              <td>{sentence(m.strategy)}</td>
              <td>{seconds(m.estimated_seconds)}</td>
              <td className="font-semibold">{seconds(m.actual_seconds)}</td>
              <td>{bytes(m.estimated_bytes_read)}</td>
              <td className="font-semibold">{bytes(m.actual_bytes_read)}</td>
              <td>{bytes(m.estimated_bytes_written)}</td>
              <td className="font-semibold">{bytes(m.actual_bytes_written)}</td>
              <td>{count(m.rows_written)}</td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}

const PAGE = 25;
const shown = (v: number | string | null | undefined) => (v == null ? "unknown" : String(v));

type RowExample = Record<string, string | number | null>;

/** The columns that differ if both rows are versions of one row, otherwise nothing. */
export function describeExample(old: RowExample | null, now: RowExample | null): string {
  const text = (row: RowExample, keys: string[]) => keys.map((k) => `${k}=${row[k] ?? "null"}`).join(", ");
  if (!old || !now) {
    const row = now ?? old;
    return row ? `${now ? "added" : "removed"} ${text(row, Object.keys(row))}` : "";
  }
  const keys = Object.keys(now);
  const same = keys.filter((k) => old[k] === now[k]);
  const changed = keys.filter((k) => old[k] !== now[k]);
  return `${text(now, same)}: ${changed.map((k) => `${k} ${old[k] ?? "null"} → ${now[k] ?? "null"}`).join(", ")}`;
}

/** Rows that really changed, next to the rows replaced to get there. */
export function RowChanges({ rows }: { rows: DiffRow[] }) {
  const models = [...new Set(rows.map((r) => r.model_id))];
  return (
    <Table
      label="Rows changed by model"
      head={[
        "Model",
        "Partitions replaced",
        "Partitions with changes",
        "Rows written",
        "Rows removed",
        "Rows added",
        "Example",
      ]}
    >
      {models.map((model) => {
        const own = rows.filter((r) => r.model_id === model);
        const known = own.every((r) => r.rows_changed);
        const sum = (side: "removed" | "added") =>
          known ? count(own.reduce((n, r) => n + (r.rows_changed?.[side] ?? 0), 0)) : "unknown";
        const changed = own.filter((r) => r.rows_changed && r.rows_changed.removed + r.rows_changed.added > 0);
        const example = changed[0]?.rows_changed;
        return (
          <tr key={model}>
            <td>{model}</td>
            <td className="num">{count(own.length)}</td>
            <td className="num">{known ? count(changed.length) : "unknown"}</td>
            <td className="num">{count(own.reduce((n, r) => n + Number(r.after?.rows ?? 0), 0))}</td>
            <td className="num font-semibold">{sum("removed")}</td>
            <td className="num font-semibold">{sum("added")}</td>
            <td className="min-w-64 text-xs">
              {example ? describeExample(example.removed_example, example.added_example) : "none"}
            </td>
          </tr>
        );
      })}
    </Table>
  );
}

export function DiffTable({ rows }: { rows: DiffRow[] }) {
  const [offset, setOffset] = useState(0);
  const [changedOnly, setChangedOnly] = useState(true);
  const flat = rows.flatMap((row) =>
    Object.keys({ ...row.before, ...row.after }).map((metric) => {
      const before = row.before?.[metric];
      const after = row.after?.[metric];
      return { row, metric, before, after, change: delta(before, after) };
    }),
  );
  const list = changedOnly ? flat.filter((f) => String(f.before) !== String(f.after)) : flat;
  const start = Math.min(offset, Math.max(0, list.length - 1));
  return (
    <>
      <label className="mb-2 flex items-center gap-1">
        <input
          type="checkbox"
          checked={changedOnly}
          onChange={(e) => (setChangedOnly(e.target.checked), setOffset(0))}
        />
        Changed values only
      </label>
      {list.length === 0 && <Empty>No partition total changed.</Empty>}
      <Table
        label="Before and after metrics"
        head={["Model", "Partition", "Metric", "Production", "Candidate", "Change"]}
      >
        {list.slice(start, start + PAGE).map((f) => (
          <tr key={`${f.row.model_id}/${f.row.partition}/${f.metric}`}>
            <td>{f.row.model_id}</td>
            <td className="whitespace-nowrap">{f.row.partition}</td>
            <td>{f.metric.replaceAll("_", " ")}</td>
            <td className="num">{f.row.before ? shown(f.before) : "no partition"}</td>
            <td className="num">{f.row.after ? shown(f.after) : "no partition"}</td>
            <td className={`num ${f.change && f.change !== "0" ? "text-rebuild font-semibold" : "text-dim"}`}>
              {f.change ?? "unknown"}
            </td>
          </tr>
        ))}
      </Table>
      <Pager offset={start} limit={PAGE} total={list.length} onChange={setOffset} />
    </>
  );
}

export function Diff({ run }: { run: Run }) {
  const state = usePoll(`diff/${run.run_id}/${run.state}`, (s) => api.diff(run.run_id, s));
  return (
    <Panel title="Before and after" note="A partition is replaced whole, even if one row in it changed">
      <Loaded state={state}>
        {(rows) =>
          rows.length ? (
            <>
              <RowChanges rows={rows} />
              <h3 className="mt-4 mb-1">Partition totals</h3>
              <DiffTable rows={rows} />
            </>
          ) : (
            <Empty>No comparison yet.</Empty>
          )
        }
      </Loaded>
    </Panel>
  );
}

export function CertificatePanel({ run }: { run: Run }) {
  const key = isActive(run) ? null : `certificate/${run.run_id}/${run.state}`;
  const state = usePoll(key, (s) => api.certificate(run.run_id, s));
  if (key === null) {
    return (
      <Panel title="Correctness certificate">
        <Empty>Issued when certification ends.</Empty>
      </Panel>
    );
  }
  if (state.error && "status" in state.error && state.error.status === 404) {
    return (
      <Panel title="Correctness certificate">
        <Empty>No certificate has been issued for this run.</Empty>
      </Panel>
    );
  }
  return (
    <Panel title="Correctness certificate">
      <Loaded state={state}>
        {(markdown) => (
          <div className="space-y-2">
            {!RECORDED && (
              <div className="flex flex-wrap gap-2">
                <a className="btn" href={api.certificateUrl(run.run_id, "json")} download>
                  Download JSON
                </a>
                <a className="btn" href={api.certificateUrl(run.run_id, "markdown")} download>
                  Download Markdown
                </a>
              </div>
            )}
            <details>
              <summary className="cursor-pointer">View certificate</summary>
              <pre className="bg-sunken mt-2 max-h-[32rem] overflow-auto rounded p-3 text-xs whitespace-pre-wrap break-words">
                {markdown}
              </pre>
            </details>
          </div>
        )}
      </Loaded>
    </Panel>
  );
}
