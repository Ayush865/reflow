import { useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../../api/endpoints";
import type { Run } from "../../api/types";
import { ErrorNote, Modal, useAction } from "../../components/ui";
import { actions } from "./runState";

export default function RunActions({ run, onChange }: { run: Run; onChange: () => void }) {
  const allowed = actions(run);
  const action = useAction();
  const navigate = useNavigate();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");

  const act = (call: () => Promise<unknown>) =>
    action.run(async () => {
      try {
        await call();
      } finally {
        onChange();
      }
    });

  return (
    <>
      <div className="flex flex-wrap gap-2">
        {allowed.cancel && (
          <button
            type="button"
            className="btn"
            disabled={action.busy}
            onClick={() => act(() => api.cancel(run.run_id))}
          >
            Cancel run
          </button>
        )}
        {allowed.retry && (
          <button type="button" className="btn" disabled={action.busy} onClick={() => act(() => api.retry(run.run_id))}>
            Retry
          </button>
        )}
        {allowed.reject && (
          <button type="button" className="btn" disabled={action.busy} onClick={() => setRejecting(true)}>
            Reject
          </button>
        )}
        {allowed.replan && (
          <button
            type="button"
            className="btn"
            disabled={action.busy}
            onClick={() =>
              act(async () => {
                const plan = await api.replan(run.run_id);
                await navigate(`/plans/${plan.plan_id}`);
              })
            }
          >
            Re-plan against current production
          </button>
        )}
      </div>
      <ErrorNote error={action.error} />
      {rejecting && (
        <Modal title="Reject run" onClose={() => setRejecting(false)}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setRejecting(false);
              void act(() => api.reject(run.run_id, reason.trim()));
            }}
          >
            <label className="block">
              Reason
              <textarea className="block w-full" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
            <div className="mt-3 flex justify-end gap-2">
              <button type="button" className="btn" onClick={() => setRejecting(false)}>
                Keep run
              </button>
              <button type="submit" className="btn btn-primary" disabled={reason.trim().length < 3}>
                Reject run
              </button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}
