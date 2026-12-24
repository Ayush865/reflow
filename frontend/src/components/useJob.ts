import { useState } from "react";
import { api } from "../api/endpoints";
import type { Job } from "../api/types";
import { usePoll } from "../lib/usePoll";
import { useAction } from "./ui";

const finished = (job: Job) => job.state !== "QUEUED" && job.state !== "RUNNING";

function reasonOf(error: unknown): string {
  if (typeof error === "string") return error;
  const message = (error as { message?: string } | null)?.message;
  return message ?? "The worker did not say why.";
}

/** Starts long-running work and follows its job until it ends. */
export function useJob(onSuccess: (job: Job) => void) {
  const [jobId, setJobId] = useState<string | null>(null);
  const action = useAction();
  const job = usePoll(
    jobId,
    async (signal) => {
      const current = await api.job(jobId as string, signal);
      if (current.state === "SUCCEEDED") onSuccess(current);
      return current;
    },
    (j) => (finished(j) ? null : 1000),
  );
  const state = job.data?.state;
  const failure =
    state === "FAILED" || state === "CANCELLED"
      ? new Error(`Job ${state?.toLowerCase()}. ${reasonOf(job.data?.error)}`)
      : undefined;
  return {
    start: (queue: () => Promise<{ job_id: string }>) =>
      action.run(async () => {
        setJobId(null);
        setJobId((await queue()).job_id);
      }),
    busy: action.busy || (jobId !== null && !job.error && (!job.data || !finished(job.data))),
    status: jobId && job.data ? `Job ${job.data.state.toLowerCase()}` : undefined,
    error: action.error ?? job.error ?? failure,
  };
}
