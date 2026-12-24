export type Grain = "date" | "week" | "month" | "quarter" | "unpartitioned";

export interface Partitions {
  grain: Grain;
  count: number;
  ranges: [string, string][];
}

export type ChangeType =
  | "SOURCE_PARTITION_CORRECTION"
  | "BUSINESS_KEY_CORRECTION"
  | "DIMENSION_ATTRIBUTE_CORRECTION"
  | "TRANSFORMATION_LOGIC_CHANGE"
  | "SCHEMA_CHANGE"
  | "LATE_ARRIVING_DATA";

export type LogicScope =
  | { type: "ALL_HISTORY" }
  | { type: "FROM_EFFECTIVE_DATE"; effective_from: string }
  | { type: "EXPLICIT_PARTITION_RANGE"; start: string; end: string }
  | { type: "CUSTOM_CONTRACT"; note: string };

export interface ChangeRequest {
  change_type: ChangeType;
  source_model: string;
  reason: string;
  changed_partitions?: { start: string; end: string }[] | null;
  changed_keys?: Record<string, string | number>[] | null;
  changed_columns?: string[] | null;
  target_logic_version?: number | null;
  scope_override?: { scope: LogicScope; reason: string } | null;
  effective_from?: string | null;
}

export type PlanningMode = "NORMAL" | "CONSERVATIVE";
export type Confidence = "EXACT_WITHIN_CONTRACT" | "CONSERVATIVE";

export interface JoinSpec {
  via_model: string;
  upstream_columns: string[];
  via_columns: string[];
}

export interface ImpactRule {
  type: string;
  window_days?: number | null;
  lookback_days?: number | null;
  lookahead_days?: number | null;
  bucket?: string;
  join?: JoinSpec;
  then?: ImpactRule;
  note?: string | null;
}

export interface Contract {
  contract_id: string;
  version: number;
  effective_at: string;
  rule: ImpactRule;
  columns_used: string[] | null;
}

export interface Model {
  model_id: string;
  version: number;
  description: string;
  layer: string;
  owner: string;
  enabled: boolean;
  kind: "source" | "transform";
  logic_versions: Record<string, string>;
  initial_logic_version: number;
  logic_change_scope: LogicScope;
  output_table: string;
  partition_column: string | null;
  partition_type: Grain;
  primary_key: string[];
  columns: { name: string; type: string; nullable: boolean }[];
  dependencies: { model_id: string; contract: Contract }[];
  logic_timeline: { default: number; overrides: unknown[] } | null;
  upstream: string[];
  downstream: string[];
  table: {
    snapshot_id: string;
    partitions: Partitions;
    files: number;
    bytes: number;
    rows: number;
  } | null;
}

export interface ModelList {
  catalog_hash: string;
  registry_fingerprint: string;
  models: Model[];
}

export interface Lineage {
  nodes: { model_id: string; layer: string; kind: string }[];
  edges: {
    upstream: string;
    downstream: string;
    contract_id: string;
    contract_version: number;
    rule: ImpactRule;
  }[];
}

export interface IndexUse {
  model_id: string;
  columns: string[];
  used: boolean;
  problem: string | null;
  index_id: string | null;
  snapshot_id: string | null;
  keys_requested: number;
  keys_found: number;
  matched_fact_rows: number;
  matches: { key: string; partitions: Partitions }[];
  matches_truncated: boolean;
}

export interface Trace {
  upstream: string;
  downstream: string;
  contract_id: string;
  contract_version: number;
  rule: ImpactRule;
  changed_inputs: Partitions;
  outputs: Partitions;
  exact: boolean;
  calculation: string;
  warning: string | null;
}

export type Strategy = "SELECTIVE_PARTITION_RECOMPUTE" | "PARTITION_RANGE_RECOMPUTE" | "FULL_TABLE_RECOMPUTE";

export interface Size {
  files: number;
  bytes: number;
  rows: number;
}

export interface Estimate {
  strategy: Strategy;
  valid: boolean;
  invalid_reason: string | null;
  write: Partitions;
  tasks: number;
  read: Size | null;
  written: Size | null;
  seconds: number | null;
  size_provenance: string;
  duration_provenance: string;
  confidence: "high" | "medium" | "low";
  notes: string[];
}

export interface PlanModel {
  model_id: string;
  layer: string;
  partition_column: string | null;
  is_root: boolean;
  recompute: boolean;
  exact: boolean;
  full_refresh: boolean;
  known: Partitions;
  contract: Partitions;
  write: Partitions;
  deferred: Partitions;
  rewrite: Partitions;
  tasks: Partitions[];
  reads: { upstream: string; partitions: Partitions; calculation: string }[];
  avoided: number;
  traces: Trace[];
  strategy: Strategy | null;
  rationale: string | null;
  estimates: Estimate[];
}

export interface Totals {
  models: number;
  write_partitions: number;
  rewrite_partitions: number;
  read_partitions: number;
  avoided_partitions: number;
  bytes_read: number | null;
  bytes_written: number | null;
  seconds: number | null;
  cost: number | null;
  currency: string | null;
}

export interface PlanDocument {
  status: "READY" | "NO_IMPACT";
  confidence: Confidence;
  mode: PlanningMode;
  change: ChangeRequest;
  root_scope: string;
  base_hash: string;
  horizon: string;
  plan_fingerprint: string;
  models: PlanModel[];
  unaffected: Trace[];
  indexes: IndexUse[];
  warnings: string[];
  totals: Totals;
}

export interface Plan {
  plan_id: string;
  change_id: string;
  created_at: string;
  supersedes: string | null;
  base_hash: string;
  document: PlanDocument;
  current_production_hash: string;
  stale: boolean;
  stale_reasons: string[];
  runs: { run_id: string; state: RunState }[];
}

export interface PlanSummary {
  plan_id: string;
  created_at: string;
  confidence: Confidence;
  status: string;
  change_type: ChangeType;
  source_model: string;
  reason: string;
  totals: Totals;
}

export interface Explanation {
  model_id: string;
  partition: string;
  selected: boolean;
  in_contract: boolean;
  summary: string;
  steps: {
    upstream: string;
    downstream: string;
    contract_id: string;
    contract_version: number;
    rule_type: string;
    exact: boolean;
    from_partitions: Partitions;
    to_partition: string;
    index_id: string | null;
    index_snapshot_id: string | null;
    keys: string[];
    text: string;
  }[];
}

export const RUN_STATES = [
  "CREATED",
  "PLANNED",
  "APPROVED",
  "QUEUED",
  "RUNNING",
  "VALIDATING",
  "READY_TO_PUBLISH",
  "PUBLISHED",
  "FAILED",
  "CANCELLED",
  "STALE",
  "REJECTED",
] as const;
export type RunState = (typeof RUN_STATES)[number];

export type Fault = "omit_partition" | "drop_row";

export interface RunSummary {
  run_id: string;
  plan_id: string;
  state: RunState;
  fault: Fault | null;
  created_at: string;
  published_at: string | null;
  published_hash: string | null;
  change_type: ChangeType;
  source_model: string;
  reason: string;
  totals: Totals;
}

export interface Measurement {
  model_id: string;
  strategy: Strategy;
  estimated_seconds: number | null;
  actual_seconds: number | null;
  estimated_bytes_read: number | null;
  actual_bytes_read: number | null;
  estimated_bytes_written: number | null;
  actual_bytes_written: number | null;
  rows_written: number | null;
}

export interface Gate {
  open: boolean;
  reasons: string[];
  warnings_to_acknowledge: string[];
}

export interface Run {
  run_id: string;
  plan_id: string;
  state: RunState;
  branch: string;
  base_hash: string;
  candidate_hash: string | null;
  published_hash: string | null;
  approved_by: string;
  fault: Fault | null;
  cancel_requested: boolean;
  error: { code: string; message: string; retryable: boolean } | null;
  created_at: string;
  finished_at: string | null;
  published_at: string | null;
  change: { reason: string; change_type: ChangeType; source_model: string } | null;
  tasks: Record<string, number>;
  totals: Totals;
  measurements: Measurement[];
  production_hash: string;
  production_moved: boolean;
  gate: Gate | null;
}

export interface Task {
  task_id: string;
  seq: number;
  model_id: string;
  partitions: Partitions;
  state: string;
  attempt: number;
  metrics: { seconds?: number; rows_written?: number } | null;
  error: unknown;
}

export interface LogLine {
  id: number;
  task_id: string | null;
  level: string;
  message: string;
  fields: Record<string, unknown>;
  at: string;
}

export interface Check {
  id: number;
  model_id: string;
  check_id: string;
  category: string;
  severity: "BLOCKER" | "WARNING" | "INFO";
  passed: boolean;
  summary: string;
  expected: string;
  measured: unknown;
}

export type Metrics = Record<string, number | string | null>;

export interface DiffRow {
  model_id: string;
  partition: string;
  before: Metrics | null;
  after: Metrics | null;
  /** Null for runs recorded before this was measured. */
  rows_changed: {
    removed: number;
    added: number;
    removed_example: Record<string, string | number | null> | null;
    added_example: Record<string, string | number | null> | null;
  } | null;
}

export interface KeyIndex {
  index_id: string;
  status: string;
  snapshot_id: string | null;
  build_mode: string;
  key_count: number | null;
  entry_count: number | null;
  indexed_rows: number | null;
  error: string | null;
  created_at: string;
}

export interface IndexInfo {
  model_id: string;
  columns: string[];
  table_snapshot_id: string | null;
  current: (KeyIndex & { fresh: boolean; problem: string | null }) | null;
  history: KeyIndex[];
}

export interface KeyLookup {
  usable: boolean;
  problem: string | null;
  index_id: string | null;
  snapshot_id: string | null;
  matches: { key: string; partitions: Partitions | null }[];
}

export interface Job {
  job_id: string;
  state: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED";
  result: { change_request?: ChangeRequest } | null;
  error: unknown;
}

export interface TablePartitions {
  model_id: string;
  catalog_hash: string;
  snapshot_id: string | null;
  partitions: { partition: string; files: number; bytes: number; rows: number }[];
}

export interface SystemInfo {
  version: string;
  production_branch: string;
  production_hash: string | null;
  demo_mode: boolean;
  warnings_block_publish: boolean;
  candidate_retention_days: number;
  key_normalization_version: number;
  resource_profile: Record<string, string | number | null>;
  queued_jobs: number;
  workers: { worker_id: string; started_at: string; seen_at: string; current_job: string | null }[];
  checks: Record<string, { ok: boolean; detail: string }>;
  services: Record<string, string>;
}

export interface AuditEvent {
  id: number;
  at: string;
  actor: string;
  event: string;
  change_id: string | null;
  plan_id: string | null;
  run_id: string | null;
  data: Record<string, unknown>;
}

export interface Page<T> {
  total: number;
  items: T[];
}
