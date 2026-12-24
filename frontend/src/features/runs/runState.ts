import type { Run } from "../../api/types";

const ACTIVE = new Set(["CREATED", "PLANNED", "APPROVED", "QUEUED", "RUNNING", "VALIDATING"]);

export const isActive = (run: Run) => ACTIVE.has(run.state);

/** Mirrors the transitions the server allows. */
export function actions(run: Run) {
  return {
    cancel: ["QUEUED", "RUNNING", "VALIDATING"].includes(run.state) && !run.cancel_requested,
    retry: run.state === "FAILED" && !!run.error?.retryable,
    reject: run.state === "READY_TO_PUBLISH",
    replan:
      ["STALE", "FAILED", "CANCELLED", "REJECTED"].includes(run.state) ||
      (run.state === "READY_TO_PUBLISH" && run.production_moved),
  };
}

export const canPublish = (run: Run) => run.state === "READY_TO_PUBLISH" && run.gate?.open === true;

export function pollDelay(run: Run): number | null {
  if (isActive(run)) return 1500;
  return run.state === "READY_TO_PUBLISH" ? 5000 : null;
}
