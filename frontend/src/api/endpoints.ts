import { request } from "./client";
import type * as T from "./types";

const v1 = "/api/v1";
const id = encodeURIComponent;

export function idempotencyKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  return search.size ? `?${search}` : "";
}

export const api = {
  models: (signal?: AbortSignal) => request<T.ModelList>(`${v1}/models`, { signal }),
  lineage: (signal?: AbortSignal) => request<T.Lineage>(`${v1}/lineage`, { signal }),
  partitions: (model: string, signal?: AbortSignal) =>
    request<T.TablePartitions>(`${v1}/tables/${id(model)}/partitions`, { signal }),
  indexes: (signal?: AbortSignal) => request<T.IndexInfo[]>(`${v1}/indexes`, { signal }),
  rebuildIndex: (model_id: string, columns: string[]) =>
    request<{ job_id: string }>(`${v1}/indexes/rebuild`, { body: { model_id, columns } }),
  lookupKeys: (model_id: string, columns: string[], keys: Record<string, string | number>[]) =>
    request<T.KeyLookup>(`${v1}/indexes/lookup`, { body: { model_id, columns, keys } }),

  preview: (change: T.ChangeRequest, mode: T.PlanningMode, signal?: AbortSignal) =>
    request<T.PlanDocument>(`${v1}/plans/preview`, { body: { change, mode }, signal }),
  createChange: (change: T.ChangeRequest, key: string) =>
    request<{ change_id: string }>(`${v1}/changes`, { body: change, headers: { "Idempotency-Key": key } }),
  createPlan: (change_id: string, mode: T.PlanningMode, key: string) =>
    request<T.Plan>(`${v1}/plans`, { body: { change_id, mode }, headers: { "Idempotency-Key": key } }),
  plans: (limit: number, offset: number, signal?: AbortSignal) =>
    request<T.Page<T.PlanSummary>>(`${v1}/plans${query({ limit, offset })}`, { signal }),
  plan: (plan: string, signal?: AbortSignal) => request<T.Plan>(`${v1}/plans/${id(plan)}`, { signal }),
  explain: (plan: string, model_id: string, partition: string, signal?: AbortSignal) =>
    request<T.Explanation>(`${v1}/plans/${id(plan)}/explain${query({ model_id, partition })}`, { signal }),

  startRun: (plan_id: string, fault: T.Fault | null, key: string) =>
    request<T.Run>(`${v1}/runs`, { body: { plan_id, fault }, headers: { "Idempotency-Key": key } }),
  runs: (limit: number, offset: number, state?: string, signal?: AbortSignal) =>
    request<T.Page<T.RunSummary>>(`${v1}/runs${query({ limit, offset, state })}`, { signal }),
  run: (run: string, signal?: AbortSignal) => request<T.Run>(`${v1}/runs/${id(run)}`, { signal }),
  tasks: (run: string, signal?: AbortSignal) => request<T.Task[]>(`${v1}/runs/${id(run)}/tasks`, { signal }),
  logs: (run: string, after: number, signal?: AbortSignal) =>
    request<T.LogLine[]>(`${v1}/runs/${id(run)}/logs${query({ after, limit: 1000 })}`, { signal }),
  checks: (run: string, signal?: AbortSignal) => request<T.Check[]>(`${v1}/runs/${id(run)}/validations`, { signal }),
  diff: (run: string, signal?: AbortSignal) => request<T.DiffRow[]>(`${v1}/runs/${id(run)}/diff`, { signal }),
  certificate: (run: string, signal?: AbortSignal) =>
    request<string>(`${v1}/runs/${id(run)}/certificate?format=markdown`, { signal, as: "text" }),
  certificateUrl: (run: string, format: "json" | "markdown") =>
    `${v1}/runs/${id(run)}/certificate?format=${format}&download=true`,
  cancel: (run: string) => request<T.Run>(`${v1}/runs/${id(run)}/cancel`, { method: "POST" }),
  retry: (run: string) => request<T.Run>(`${v1}/runs/${id(run)}/retry`, { method: "POST" }),
  reject: (run: string, reason: string) => request<T.Run>(`${v1}/runs/${id(run)}/reject`, { body: { reason } }),
  replan: (run: string) => request<T.Plan>(`${v1}/runs/${id(run)}/replan`, { method: "POST" }),
  publish: (run: string, acknowledge_warnings: boolean) =>
    request<T.Run>(`${v1}/runs/${id(run)}/publish`, { body: { acknowledge_warnings } }),

  demo: (operation: string, body?: Record<string, unknown>) =>
    request<{ job_id: string }>(`${v1}/demo/${operation}`, { method: "POST", body }),
  job: (job: string, signal?: AbortSignal) => request<T.Job>(`${v1}/jobs/${id(job)}`, { signal }),
  system: (signal?: AbortSignal) => request<T.SystemInfo>(`${v1}/system/info`, { signal }),
  audit: (params: { limit: number; offset?: number; run_id?: string }, signal?: AbortSignal) =>
    request<T.Page<T.AuditEvent>>(`${v1}/audit${query(params)}`, { signal }),
};
