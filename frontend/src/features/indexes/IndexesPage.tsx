import { useState } from "react";
import { api } from "../../api/endpoints";
import type { IndexInfo, KeyLookup, Model } from "../../api/types";
import { Empty, ErrorNote, Loaded, Page, Panel, Table, Verdict, useAction } from "../../components/ui";
import { useJob } from "../../components/useJob";
import { count, ranges, sentence, time } from "../../lib/format";
import { RECORDED } from "../../lib/recorded";
import { usePoll } from "../../lib/usePoll";
import { parseKeys } from "../change/form";

function Lookup({ index, model }: { index: IndexInfo; model: Model }) {
  const [text, setText] = useState("");
  const [result, setResult] = useState<KeyLookup>();
  const [problem, setProblem] = useState<string>();
  const action = useAction();
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        setResult(undefined);
        const { keys, error } = parseKeys(text, index.columns, model);
        const tooMany = keys.length > 100 ? "At most 100 keys per lookup." : undefined;
        setProblem(error ?? tooMany);
        if (error || tooMany) return;
        void action.run(async () => setResult(await api.lookupKeys(index.model_id, index.columns, keys)));
      }}
    >
      <label className="block font-medium">
        Look up keys ({index.columns.join(", ")}), one per line
        <textarea className="block w-full max-w-md" rows={2} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {problem && <p className="text-bad text-xs">{problem}</p>}
      <button type="submit" className="btn mt-1" disabled={action.busy}>
        Look up
      </button>
      <ErrorNote error={action.error} />
      <div aria-live="polite">
        {result && !result.usable && (
          <p className="text-warn mt-2">The index cannot be used: {result.problem}. No answer is given from it.</p>
        )}
        {result?.usable && (
          <Table label="Lookup result" head={["Key", "Partitions", "Matching partitions"]}>
            {result.matches.map((m) => (
              <tr key={m.key}>
                <td>
                  <code>{m.key}</code>
                </td>
                <td>{m.partitions ? count(m.partitions.count) : 0}</td>
                <td>{m.partitions ? ranges(m.partitions, 20) : "key is not in this table"}</td>
              </tr>
            ))}
          </Table>
        )}
      </div>
    </form>
  );
}

function Index({ index, model, onRebuilt }: { index: IndexInfo; model?: Model; onRebuilt: () => void }) {
  const job = useJob(onRebuilt);
  const { current } = index;
  return (
    <Panel
      title={`${index.model_id} (${index.columns.join(", ")})`}
      note={<Verdict ok={current?.fresh ?? false} yes="Fresh" no="Not usable" />}
    >
      <div className="space-y-3">
        <p>
          {!current
            ? "Never built. Plans widen to every partition."
            : current.fresh
              ? "Matches the current table snapshot, so plans can narrow with it."
              : `Cannot be used: ${current.problem}. Plans widen to every partition.`}
        </p>
        <p className="text-dim text-xs break-all">
          Table snapshot <code>{index.table_snapshot_id ?? "unknown"}</code>
          {current && (
            <>
              , index snapshot <code>{current.snapshot_id ?? "unknown"}</code>. {count(current.key_count)} keys,{" "}
              {count(current.entry_count)} entries, {count(current.indexed_rows)} rows.
            </>
          )}
        </p>
        {!RECORDED && (
          <div>
            <ErrorNote error={job.error} />
            <button
              type="button"
              className="btn"
              disabled={job.busy}
              onClick={() => job.start(() => api.rebuildIndex(index.model_id, index.columns))}
            >
              {job.busy ? "Rebuilding" : "Rebuild index"}
            </button>
            {job.status && <span className="text-dim ml-2">{job.status}</span>}
          </div>
        )}
        {model && !RECORDED && <Lookup index={index} model={model} />}
        <div>
          <h3>History</h3>
          {index.history.length === 0 ? (
            <Empty>No builds.</Empty>
          ) : (
            <Table
              label={`Index history of ${index.model_id}`}
              head={["Built", "Status", "Mode", "Table snapshot", "Keys", "Entries"]}
            >
              {index.history.map((h) => (
                <tr key={h.index_id}>
                  <td className="whitespace-nowrap">{time(h.created_at)}</td>
                  <td>
                    {sentence(h.status)}
                    {h.error && <span className="text-bad block">{h.error}</span>}
                  </td>
                  <td>{h.build_mode}</td>
                  <td>
                    <code>{h.snapshot_id ?? "unknown"}</code>
                  </td>
                  <td>{count(h.key_count)}</td>
                  <td>{count(h.entry_count)}</td>
                </tr>
              ))}
            </Table>
          )}
        </div>
      </div>
    </Panel>
  );
}

export default function IndexesPage() {
  const indexes = usePoll("indexes", api.indexes, () => 10_000);
  const models = usePoll("models", api.models);
  return (
    <Page title="Key indexes">
      <Loaded state={indexes}>
        {(list) =>
          list.length === 0 ? (
            <Empty>No contract needs a key index.</Empty>
          ) : (
            list.map((i) => (
              <Index
                key={`${i.model_id}/${i.columns.join()}`}
                index={i}
                model={models.data?.models.find((m) => m.model_id === i.model_id)}
                onRebuilt={indexes.reload}
              />
            ))
          )
        }
      </Loaded>
    </Page>
  );
}
