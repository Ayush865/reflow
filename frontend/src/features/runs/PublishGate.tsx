import { useState } from "react";
import { api } from "../../api/endpoints";
import type { Check, Run, Task } from "../../api/types";
import { ErrorNote, Hash, Modal, Notice, Panel, Verdict, useAction } from "../../components/ui";
import { count, time } from "../../lib/format";
import { RECORDED } from "../../lib/recorded";
import { canPublish } from "./runState";

interface Props {
  run: Run;
  tasks: Task[];
  checks: Check[];
  onChange: () => void;
}

function Confirm({ run, tasks, checks, onClose, onChange }: Props & { onClose: () => void }) {
  const [acknowledged, setAcknowledged] = useState(false);
  const action = useAction();
  const warnings = run.gate?.warnings_to_acknowledge ?? [];
  const models = new Map<string, number>();
  for (const task of tasks) models.set(task.model_id, (models.get(task.model_id) ?? 0) + task.partitions.count);
  const passed = checks.filter((c) => c.passed).length;

  return (
    <Modal title="Publish to production" onClose={onClose}>
      <p>
        Moves production from <Hash value={run.base_hash} /> to the certified commit <Hash value={run.candidate_hash} />
        .
      </p>
      <ul className="my-2">
        {[...models].map(([model, partitions]) => (
          <li key={model} className="break-all">
            <strong>{model}</strong>: {count(partitions)} partition{partitions === 1 ? "" : "s"}
          </li>
        ))}
      </ul>
      <p>
        {passed} of {checks.length} checks passed.
      </p>
      {run.fault && <p className="text-bad">This run was sabotaged on purpose ({run.fault}).</p>}
      {warnings.length > 0 && (
        <div className="border-warn my-2 border-l-4 pl-2">
          <ul className="list-disc pl-4">
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
          <label className="mt-1 flex items-start gap-2 font-medium">
            <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />I have
            read these warnings and want to publish anyway
          </label>
        </div>
      )}
      <ErrorNote error={action.error} />
      <div className="mt-3 flex justify-end gap-2">
        <button type="button" className="btn" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={action.busy || !canPublish(run) || (warnings.length > 0 && !acknowledged)}
          onClick={() =>
            action.run(async () => {
              try {
                await api.publish(run.run_id, acknowledged);
                onClose();
              } finally {
                onChange();
              }
            })
          }
        >
          {action.busy ? "Publishing" : "Publish"}
        </button>
      </div>
    </Modal>
  );
}

export default function PublishGate(props: Props) {
  const { run } = props;
  const [open, setOpen] = useState(false);
  if (run.state === "PUBLISHED") {
    return (
      <Notice tone="good" title="Published">
        Production is now at <code className="break-all">{run.published_hash}</code>, published {time(run.published_at)}
        .
      </Notice>
    );
  }
  return (
    <Panel
      title="Publish gate"
      note={run.gate ? <Verdict ok={run.gate.open} yes="Open" no="Closed" /> : "Not evaluated yet"}
    >
      {!run.gate && <p className="text-dim">The gate is evaluated once checks have run.</p>}
      {run.gate && run.gate.reasons.length > 0 && (
        <ul className="mb-2 list-disc pl-5">
          {run.gate.reasons.map((r) => (
            <li key={r} className="break-words">
              {r}
            </li>
          ))}
        </ul>
      )}
      {run.gate?.open && (
        <p className="mb-2">
          Certified against production <Hash value={run.base_hash} />.
          {run.gate.warnings_to_acknowledge.length > 0 &&
            ` ${run.gate.warnings_to_acknowledge.length} warning(s) to acknowledge.`}
        </p>
      )}
      {!RECORDED && (
        <button type="button" className="btn btn-primary" disabled={!canPublish(run)} onClick={() => setOpen(true)}>
          Publish
        </button>
      )}
      {open && <Confirm {...props} onClose={() => setOpen(false)} />}
    </Panel>
  );
}
