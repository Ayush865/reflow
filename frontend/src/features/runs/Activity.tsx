import { useEffect, useRef } from "react";
import { api } from "../../api/endpoints";
import type { LogLine, Run, Task } from "../../api/types";
import { Empty, ErrorNote, Panel, Table, Verdict } from "../../components/ui";
import { count, ranges, seconds, sentence, time } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";
import { isActive } from "./runState";

export function Timeline({ run }: { run: Run }) {
  const events = usePoll(`timeline/${run.run_id}/${run.state}/${run.cancel_requested}`, (s) =>
    api.audit({ run_id: run.run_id, limit: 200 }, s),
  );
  const items = [...(events.data?.items ?? [])].reverse();
  return (
    <Panel title="Timeline">
      <ErrorNote error={events.error} retry={events.reload} />
      <ol className="flex flex-wrap gap-x-5 gap-y-2">
        {items.map((e) => (
          <li key={e.id} className="border-accent border-l-2 pl-2">
            <p className="font-medium">{sentence(e.event.replace(/^[a-z]+\./, ""))}</p>
            <p className="text-dim text-xs">
              {time(e.at).slice(11)} by {e.actor}
            </p>
          </li>
        ))}
      </ol>
    </Panel>
  );
}

export function Tasks({ tasks }: { tasks: Task[] }) {
  return (
    <Panel title="Tasks">
      {tasks.length === 0 ? (
        <Empty>No tasks.</Empty>
      ) : (
        <Table label="Tasks" head={["#", "Model", "Partitions", "State", "Attempts", "Duration", "Rows written"]}>
          {tasks.map((t) => (
            <tr key={t.task_id}>
              <td>{t.seq}</td>
              <td>{t.model_id}</td>
              <td>
                {count(t.partitions.count)}
                <span className="text-dim block text-xs">{ranges(t.partitions, 4)}</span>
              </td>
              <td>
                {t.state === "SUCCEEDED" || t.state === "FAILED" ? (
                  <Verdict ok={t.state === "SUCCEEDED"} yes="Succeeded" />
                ) : (
                  sentence(t.state)
                )}
                {t.error != null && (
                  <span className="text-bad block text-xs break-words">{JSON.stringify(t.error)}</span>
                )}
              </td>
              <td>{t.attempt}</td>
              <td>{seconds(t.metrics?.seconds)}</td>
              <td>{count(t.metrics?.rows_written)}</td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}

const SHOWN = 500;

export function Logs({ run }: { run: Run }) {
  const seen = useRef<{ run: string; lines: LogLine[] }>({ run: "", lines: [] });
  const active = isActive(run);
  const logs = usePoll(
    `logs/${run.run_id}/${run.state}`,
    async (signal) => {
      if (seen.current.run !== run.run_id) seen.current = { run: run.run_id, lines: [] };
      for (;;) {
        const next = await api.logs(run.run_id, seen.current.lines.at(-1)?.id ?? 0, signal);
        const after = seen.current.lines.at(-1)?.id ?? 0;
        seen.current.lines = seen.current.lines.concat(next.filter((l) => l.id > after));
        if (next.length < 1000) return seen.current.lines;
      }
    },
    () => (active ? 1500 : null),
  );
  const lines = logs.data ?? seen.current.lines;
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (active && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines.length, active]);
  return (
    <Panel
      title="Logs"
      note={lines.length > SHOWN ? `Last ${SHOWN} of ${lines.length} lines` : `${lines.length} lines`}
    >
      <ErrorNote error={logs.error} retry={logs.reload} />
      <div
        ref={box}
        role="log"
        aria-label="Run log"
        tabIndex={0}
        className="bg-sunken max-h-80 overflow-auto rounded p-2 text-xs"
      >
        {lines.slice(-SHOWN).map((l) => (
          <p
            key={l.id}
            className={`break-words ${l.level === "ERROR" ? "text-bad" : l.level === "WARNING" ? "text-warn" : ""}`}
          >
            <span className="text-dim">{l.at.slice(11, 19)}</span> {l.level} {l.message}
            {Object.keys(l.fields).length > 0 && <span className="text-dim"> {JSON.stringify(l.fields)}</span>}
            {l.task_id && <span className="text-dim"> [{l.task_id.split("_").at(-1)}]</span>}
          </p>
        ))}
        {lines.length === 0 && <p className="text-dim">No log lines yet.</p>}
      </div>
    </Panel>
  );
}
