import { useState } from "react";
import { useNavigate } from "react-router";
import { api, idempotencyKey } from "../../api/endpoints";
import type { Fault, Plan } from "../../api/types";
import { ErrorNote, Panel, useAction } from "../../components/ui";

export default function Approve({ plan, demo }: { plan: Plan; demo: boolean }) {
  const [fault, setFault] = useState<Fault | "">("");
  const [key] = useState(idempotencyKey);
  const action = useAction();
  const navigate = useNavigate();
  const blocked =
    plan.document.status === "NO_IMPACT"
      ? "Nothing needs to be rebuilt."
      : plan.stale
        ? "This plan is stale. Plan the change again."
        : undefined;

  const start = () =>
    action.run(async () => {
      const run = await api.startRun(plan.plan_id, fault || null, `${key}-${fault}`);
      await navigate(`/runs/${run.run_id}`);
    });

  return (
    <Panel title="Approve and run" note="Writes to an isolated branch. Nothing is published.">
      <ErrorNote error={action.error} />
      <div className="flex flex-wrap items-end gap-3">
        {demo && (
          <label className="border-bad rounded border border-dashed px-2 py-1">
            <span className="block text-xs">Demo sabotage: inject a fault that certification should catch</span>
            <select value={fault} onChange={(e) => setFault(e.target.value as Fault | "")} disabled={!!blocked}>
              <option value="">No sabotage</option>
              <option value="omit_partition">Sabotage: planner omits one affected partition</option>
              <option value="drop_row">Sabotage: executor drops a row</option>
            </select>
          </label>
        )}
        <button type="button" className="btn btn-primary" disabled={!!blocked || action.busy} onClick={start}>
          {action.busy ? "Starting" : "Approve and run"}
        </button>
        {blocked && <span className="text-dim">{blocked}</span>}
      </div>
    </Panel>
  );
}
