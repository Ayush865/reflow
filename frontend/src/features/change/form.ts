import type { ChangeRequest, ChangeType, Lineage, LogicScope, Model } from "../../api/types";

export const CHANGE_TYPES: { value: ChangeType; label: string; help: string }[] = [
  {
    value: "DIMENSION_ATTRIBUTE_CORRECTION",
    label: "Dimension attribute correction",
    help: "Attributes of specific keys were wrong.",
  },
  {
    value: "BUSINESS_KEY_CORRECTION",
    label: "Business key correction",
    help: "Records of specific keys were wrong. List old and new values if the key changed.",
  },
  {
    value: "SOURCE_PARTITION_CORRECTION",
    label: "Source partition correction",
    help: "Data in existing partitions was corrected.",
  },
  {
    value: "LATE_ARRIVING_DATA",
    label: "Late-arriving data",
    help: "Records arrived for business dates already processed.",
  },
  {
    value: "TRANSFORMATION_LOGIC_CHANGE",
    label: "Transformation logic change",
    help: "A model moves to another declared logic version.",
  },
  { value: "SCHEMA_CHANGE", label: "Schema change", help: "Columns changed. Affects all history of the model." },
];

const KEY_TYPES = new Set(["string", "int", "long", "bigint", "date"]);
const NUMERIC = new Set(["int", "long", "bigint"]);

export const isKeyChange = (t: ChangeType) => t === "BUSINESS_KEY_CORRECTION" || t === "DIMENSION_ATTRIBUTE_CORRECTION";
export const isPartitionChange = (t: ChangeType) => t === "SOURCE_PARTITION_CORRECTION" || t === "LATE_ARRIVING_DATA";
export const usesColumns = (t: ChangeType) => isKeyChange(t) || t === "SCHEMA_CHANGE";

export interface Form {
  changeType: ChangeType;
  sourceModel: string;
  reason: string;
  start: string;
  end: string;
  keyColumns: string[];
  keys: string;
  columns: string[];
  logicVersion: string;
  scope: "" | "ALL_HISTORY" | "FROM_EFFECTIVE_DATE" | "EXPLICIT_PARTITION_RANGE";
  scopeStart: string;
  scopeEnd: string;
  scopeReason: string;
  effectiveFrom: string;
}

export const EMPTY_FORM: Form = {
  changeType: "DIMENSION_ATTRIBUTE_CORRECTION",
  sourceModel: "",
  reason: "",
  start: "",
  end: "",
  keyColumns: [],
  keys: "",
  columns: [],
  logicVersion: "",
  scope: "",
  scopeStart: "",
  scopeEnd: "",
  scopeReason: "",
  effectiveFrom: "",
};

export function sourcesFor(type: ChangeType, models: Model[]): Model[] {
  return models.filter(
    (m) => m.enabled && (type !== "TRANSFORMATION_LOGIC_CHANGE" || Object.keys(m.logic_versions).length > 0),
  );
}

export const keyCandidates = (model: Model) => model.columns.filter((c) => KEY_TYPES.has(c.type));

/** The columns a downstream join looks keys up by, else the primary key. */
export function defaultKeyColumns(model: Model, lineage: Lineage): string[] {
  const join = lineage.edges.find((e) => e.upstream === model.model_id && e.rule.join)?.rule.join;
  return [...(join?.upstream_columns ?? model.primary_key)].sort();
}

export function fromChange(change: ChangeRequest): Form {
  const scope = change.scope_override?.scope;
  const range = change.changed_partitions?.[0];
  const keyColumns = Object.keys(change.changed_keys?.[0] ?? {}).sort();
  return {
    ...EMPTY_FORM,
    changeType: change.change_type,
    sourceModel: change.source_model,
    reason: change.reason,
    start: range?.start ?? "",
    end: range?.end ?? "",
    keyColumns,
    keys: (change.changed_keys ?? []).map((k) => keyColumns.map((c) => k[c]).join(", ")).join("\n"),
    columns: change.changed_columns ?? [],
    logicVersion: change.target_logic_version?.toString() ?? "",
    scope: scope && scope.type !== "CUSTOM_CONTRACT" ? scope.type : "",
    scopeStart:
      scope?.type === "FROM_EFFECTIVE_DATE"
        ? scope.effective_from
        : scope?.type === "EXPLICIT_PARTITION_RANGE"
          ? scope.start
          : "",
    scopeEnd: scope?.type === "EXPLICIT_PARTITION_RANGE" ? scope.end : "",
    scopeReason: change.scope_override?.reason ?? "",
    effectiveFrom: change.effective_from ?? "",
  };
}

export type Errors = Partial<Record<keyof Form, string>>;

export function parseKeys(
  text: string,
  columns: string[],
  model: Model,
): { keys: Record<string, string | number>[]; error?: string } {
  const keys: Record<string, string | number>[] = [];
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  if (!columns.length) return { keys, error: "Choose at least one key column." };
  if (!lines.length) return { keys, error: "Enter at least one key." };
  if (lines.length > 10_000) return { keys, error: "At most 10,000 keys." };
  for (const [index, line] of lines.entries()) {
    const parts = columns.length === 1 ? [line] : line.split(",").map((p) => p.trim());
    if (parts.length !== columns.length || parts.some((p) => !p)) {
      return { keys, error: `Line ${index + 1}: give ${columns.length} values (${columns.join(", ")}).` };
    }
    const key: Record<string, string | number> = {};
    for (const [i, column] of columns.entries()) {
      const type = model.columns.find((c) => c.name === column)?.type ?? "string";
      const raw = parts[i] as string;
      if (NUMERIC.has(type)) {
        if (!/^-?\d+$/.test(raw) || !Number.isSafeInteger(Number(raw))) {
          return { keys, error: `Line ${index + 1}: ${column} must be a whole number.` };
        }
        key[column] = Number(raw);
      } else if (type === "date" && !/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
        return { keys, error: `Line ${index + 1}: ${column} must be a date (YYYY-MM-DD).` };
      } else {
        key[column] = raw;
      }
    }
    keys.push(key);
  }
  return { keys };
}

function bounds(model: Model): [string, string] | null {
  const list = model.table?.partitions.ranges;
  return list?.length ? [list[0]![0], list.at(-1)![1]] : null;
}

export const partitionBounds = bounds;

function alignment(value: string, grain: Model["partition_type"]): string | null {
  const date = new Date(`${value}T00:00:00Z`);
  if (grain === "week" && date.getUTCDay() !== 1) return "Use the Monday that starts the week.";
  if (grain === "month" && date.getUTCDate() !== 1) return "Use the first day of the month.";
  if (grain === "quarter" && (date.getUTCDate() !== 1 || date.getUTCMonth() % 3 !== 0)) {
    return "Use the first day of the quarter.";
  }
  return null;
}

export function build(form: Form, model: Model | undefined): { change?: ChangeRequest; errors: Errors } {
  const errors: Errors = {};
  if (!model) return { errors: { sourceModel: "Choose a source model." } };
  const type = form.changeType;
  const reason = form.reason.trim();
  if (reason.length < 3) errors.reason = "Give a reason of at least 3 characters.";
  const change: ChangeRequest = { change_type: type, source_model: model.model_id, reason };

  if (isPartitionChange(type)) {
    if (model.partition_type === "unpartitioned") {
      change.changed_partitions = [{ start: "*", end: "*" }];
    } else {
      const range = bounds(model);
      for (const field of ["start", "end"] as const) {
        const value = form[field];
        if (!value) errors[field] = "Required.";
        else {
          const misaligned = alignment(value, model.partition_type);
          if (misaligned) errors[field] = misaligned;
          else if (type === "SOURCE_PARTITION_CORRECTION" && range && (value < range[0] || value > range[1])) {
            errors[field] = `The table holds ${range[0]} to ${range[1]}.`;
          }
        }
      }
      if (!errors.start && !errors.end && form.start > form.end) errors.end = "End is before start.";
      change.changed_partitions = [{ start: form.start, end: form.end }];
    }
  }
  if (isKeyChange(type)) {
    const { keys, error } = parseKeys(form.keys, form.keyColumns, model);
    if (error) errors.keys = error;
    change.changed_keys = keys;
  }
  if (usesColumns(type)) {
    const known = form.columns.filter((c) => model.columns.some((m) => m.name === c));
    if (known.length) change.changed_columns = known;
    else if (type !== "BUSINESS_KEY_CORRECTION") errors.columns = "Choose the columns that changed.";
  }
  if (type === "TRANSFORMATION_LOGIC_CHANGE") {
    if (!(form.logicVersion in model.logic_versions)) errors.logicVersion = "Choose a logic version.";
    else change.target_logic_version = Number(form.logicVersion);
    if (form.scope) {
      let scope: LogicScope = { type: "ALL_HISTORY" };
      if (form.scope === "FROM_EFFECTIVE_DATE") {
        if (!form.scopeStart) errors.scopeStart = "Required.";
        scope = { type: form.scope, effective_from: form.scopeStart };
      } else if (form.scope === "EXPLICIT_PARTITION_RANGE") {
        if (!form.scopeStart) errors.scopeStart = "Required.";
        if (!form.scopeEnd) errors.scopeEnd = "Required.";
        else if (form.scopeStart > form.scopeEnd) errors.scopeEnd = "End is before start.";
        scope = { type: form.scope, start: form.scopeStart, end: form.scopeEnd };
      }
      if (form.scopeReason.trim().length < 10) {
        errors.scopeReason = "A scope override needs a reason of at least 10 characters.";
      }
      change.scope_override = { scope, reason: form.scopeReason.trim() };
    }
  }
  if (isKeyChange(type) && form.effectiveFrom) change.effective_from = form.effectiveFrom;
  return Object.keys(errors).length ? { errors } : { change, errors };
}
