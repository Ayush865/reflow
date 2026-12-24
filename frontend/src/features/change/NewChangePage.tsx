import { useState } from "react";
import { useLocation, useNavigate } from "react-router";
import { api, idempotencyKey } from "../../api/endpoints";
import type { ChangeRequest, Lineage, Model, PlanDocument, PlanningMode } from "../../api/types";
import {
  ConfidenceTag,
  Empty,
  ErrorNote,
  Facts,
  Loaded,
  Loading,
  Page,
  Panel,
  Table,
  useAction,
} from "../../components/ui";
import { bytes, count, grainNoun, ranges, seconds } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";
import ChangeForm from "./ChangeForm";
import { EMPTY_FORM, build, fromChange, sourcesFor } from "./form";

function pause(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(signal.reason);
    });
  });
}

function Preview({ document }: { document: PlanDocument }) {
  const { totals } = document;
  return (
    <div className="space-y-2">
      <ConfidenceTag value={document.confidence} />
      {document.status === "NO_IMPACT" && <p>No partition needs to be rebuilt.</p>}
      <Facts
        items={[
          ["Models to recompute", count(totals.models)],
          ["Partitions rewritten", count(totals.rewrite_partitions)],
          ["Partitions read", count(totals.read_partitions)],
          ["Partitions avoided", count(totals.avoided_partitions)],
          ["Estimated bytes read", bytes(totals.bytes_read)],
          ["Estimated time", seconds(totals.seconds)],
        ]}
      />
      <Table label="Preview by model" head={["Model", "Partitions rewritten"]}>
        {document.models
          .filter((m) => m.recompute)
          .map((m) => (
            <tr key={m.model_id}>
              <td className="whitespace-nowrap">{m.model_id}</td>
              <td>
                {m.rewrite.count} of {m.known.count} {grainNoun(m.known.grain, m.known.count)}
                <span className="text-dim block text-xs">{ranges(m.rewrite, 4)}</span>
              </td>
            </tr>
          ))}
      </Table>
      {document.warnings.length > 0 && (
        <ul className="text-warn list-disc pl-5">
          {document.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Editor({ models, lineage, initial }: { models: Model[]; lineage: Lineage; initial?: ChangeRequest }) {
  const [form, setForm] = useState(() => (initial ? fromChange(initial) : EMPTY_FORM));
  const [mode, setMode] = useState<PlanningMode>("NORMAL");
  const [key, setKey] = useState(idempotencyKey);
  const action = useAction();
  const navigate = useNavigate();
  const model = sourcesFor(form.changeType, models).find((m) => m.model_id === form.sourceModel);
  const { change } = build(form, model);
  const preview = usePoll(change ? `${mode}${JSON.stringify(change)}` : null, async (signal) => {
    await pause(400, signal);
    return api.preview(change as ChangeRequest, mode, signal);
  });

  const submit = () =>
    action.run(async () => {
      const created = await api.createChange(change as ChangeRequest, key);
      const plan = await api.createPlan(created.change_id, mode, `${key}-plan`);
      await navigate(`/plans/${plan.plan_id}`);
    });

  const edit =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value);
      setKey(idempotencyKey());
    };

  return (
    <div className="grid items-start gap-4 lg:grid-cols-2">
      <Panel title="What changed">
        <ErrorNote error={action.error} />
        <ChangeForm
          form={form}
          onChange={edit(setForm)}
          mode={mode}
          onMode={edit(setMode)}
          models={models}
          lineage={lineage}
          busy={action.busy}
          onSubmit={submit}
        />
      </Panel>
      <Panel title="Preview" note="Read-only. Nothing is saved until you create the plan.">
        <div aria-live="polite">
          <ErrorNote error={preview.error} retry={preview.reload} />
          {!change && <Empty>Complete the form to see what would be rebuilt.</Empty>}
          {change && preview.loading && <Loading />}
          {preview.data && <Preview document={preview.data} />}
        </div>
      </Panel>
    </div>
  );
}

export default function NewChangePage() {
  const location = useLocation();
  const initial = (location.state as { change?: ChangeRequest } | null)?.change;
  const models = usePoll("models", api.models);
  const lineage = usePoll("lineage", api.lineage);
  return (
    <Page title="New change">
      <Loaded state={models}>
        {(list) => (
          <Loaded state={lineage}>
            {(graph) => <Editor key={location.key} models={list.models} lineage={graph} initial={initial} />}
          </Loaded>
        )}
      </Loaded>
    </Page>
  );
}
