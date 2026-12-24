import { useId, useState, type ReactNode } from "react";
import type { Lineage, Model, PlanningMode } from "../../api/types";
import {
  CHANGE_TYPES,
  build,
  defaultKeyColumns,
  isKeyChange,
  isPartitionChange,
  keyCandidates,
  partitionBounds,
  sourcesFor,
  usesColumns,
  type Errors,
  type Form,
} from "./form";

function Field({
  label,
  error,
  hint,
  children,
}: {
  label: string;
  error?: string;
  hint?: ReactNode;
  children: (props: { id: string; "aria-invalid": boolean; "aria-describedby": string }) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="block font-medium">
        {label}
      </label>
      {children({ id, "aria-invalid": !!error, "aria-describedby": `${id}-note` })}
      <p id={`${id}-note`} className={`text-xs ${error ? "text-bad" : "text-dim"}`}>
        {error ?? hint}
      </p>
    </div>
  );
}

function Choices({
  legend,
  options,
  chosen,
  error,
  onChange,
}: {
  legend: string;
  options: string[];
  chosen: string[];
  error?: string;
  onChange: (next: string[]) => void;
}) {
  return (
    <fieldset>
      <legend className="font-medium">{legend}</legend>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {options.map((o) => (
          <label key={o} className="flex items-center gap-1">
            <input
              type="checkbox"
              checked={chosen.includes(o)}
              onChange={(e) => onChange(e.target.checked ? [...chosen, o].sort() : chosen.filter((c) => c !== o))}
            />
            {o}
          </label>
        ))}
      </div>
      {error && <p className="text-bad text-xs">{error}</p>}
    </fieldset>
  );
}

interface Props {
  form: Form;
  onChange: (form: Form) => void;
  mode: PlanningMode;
  onMode: (mode: PlanningMode) => void;
  models: Model[];
  lineage: Lineage;
  busy: boolean;
  onSubmit: () => void;
}

export default function ChangeForm({ form, onChange, mode, onMode, models, lineage, busy, onSubmit }: Props) {
  const [touched, setTouched] = useState(false);
  const sources = sourcesFor(form.changeType, models);
  const model = sources.find((m) => m.model_id === form.sourceModel);
  const { errors } = build(form, model);
  const shown: Errors = touched ? errors : {};
  const set = (patch: Partial<Form>) => onChange({ ...form, ...patch });
  const type = form.changeType;
  const bounds = model ? partitionBounds(model) : null;
  const limit = type === "SOURCE_PARTITION_CORRECTION" && bounds ? { min: bounds[0], max: bounds[1] } : {};

  const chooseModel = (id: string) => {
    const next = models.find((m) => m.model_id === id);
    set({
      sourceModel: id,
      keyColumns: next ? defaultKeyColumns(next, lineage) : [],
      columns: [],
      logicVersion: "",
      start: "",
      end: "",
    });
  };

  return (
    <form
      noValidate
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        setTouched(true);
        if (Object.keys(errors).length === 0) onSubmit();
      }}
    >
      <Field label="Change type" hint={CHANGE_TYPES.find((t) => t.value === type)?.help}>
        {(p) => (
          <select
            {...p}
            className="w-full"
            value={type}
            onChange={(e) => {
              const changeType = e.target.value as Form["changeType"];
              const keep = sourcesFor(changeType, models).some((m) => m.model_id === form.sourceModel);
              const keys = form.keyColumns.length || !model ? form.keyColumns : defaultKeyColumns(model, lineage);
              set({ changeType, ...(keep ? { keyColumns: keys } : { sourceModel: "", keyColumns: [], columns: [] }) });
            }}
          >
            {CHANGE_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        )}
      </Field>

      <Field label="Source model" error={shown.sourceModel} hint={model?.description}>
        {(p) => (
          <select
            {...p}
            className="w-full"
            value={model ? form.sourceModel : ""}
            onChange={(e) => chooseModel(e.target.value)}
          >
            <option value="">Choose a model</option>
            {sources.map((m) => (
              <option key={m.model_id} value={m.model_id}>
                {m.model_id}
              </option>
            ))}
          </select>
        )}
      </Field>

      {model &&
        isPartitionChange(type) &&
        (model.partition_type === "unpartitioned" ? (
          <p>This table is unpartitioned, so the whole table is the changed partition.</p>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {(["start", "end"] as const).map((field) => (
              <Field
                key={field}
                label={field === "start" ? "First changed partition" : "Last changed partition"}
                error={shown[field]}
                hint={bounds ? `Table holds ${bounds[0]} to ${bounds[1]}` : "Table has no data"}
              >
                {(p) => (
                  <input
                    {...p}
                    {...limit}
                    type="date"
                    className="w-full"
                    value={form[field]}
                    onChange={(e) =>
                      set({
                        [field]: e.target.value,
                        ...(field === "start" && !form.end ? { end: e.target.value } : {}),
                      })
                    }
                  />
                )}
              </Field>
            ))}
          </div>
        ))}

      {model && isKeyChange(type) && (
        <>
          <Choices
            legend="Key columns"
            options={keyCandidates(model).map((c) => c.name)}
            chosen={form.keyColumns}
            onChange={(keyColumns) => set({ keyColumns })}
          />
          <Field
            label="Changed keys"
            error={shown.keys}
            hint={form.keyColumns.length > 1 ? `One key per line: ${form.keyColumns.join(", ")}` : "One key per line"}
          >
            {(p) => (
              <textarea
                {...p}
                rows={3}
                className="w-full"
                value={form.keys}
                onChange={(e) => set({ keys: e.target.value })}
              />
            )}
          </Field>
        </>
      )}

      {model && usesColumns(type) && (
        <Choices
          legend={type === "BUSINESS_KEY_CORRECTION" ? "Changed columns (optional)" : "Changed columns"}
          options={model.columns.map((c) => c.name)}
          chosen={form.columns}
          error={shown.columns}
          onChange={(columns) => set({ columns })}
        />
      )}

      {model && isKeyChange(type) && (
        <Field label="Effective from (optional)" hint="Recorded with the change. It does not narrow a key correction.">
          {(p) => (
            <input
              {...p}
              type="date"
              value={form.effectiveFrom}
              onChange={(e) => set({ effectiveFrom: e.target.value })}
            />
          )}
        </Field>
      )}

      {model && type === "TRANSFORMATION_LOGIC_CHANGE" && (
        <>
          <Field
            label="Target logic version"
            error={shown.logicVersion}
            hint={`Currently version ${model.logic_timeline?.default ?? model.initial_logic_version}`}
          >
            {(p) => (
              <select {...p} value={form.logicVersion} onChange={(e) => set({ logicVersion: e.target.value })}>
                <option value="">Choose a version</option>
                {Object.entries(model.logic_versions).map(([version, entry]) => (
                  <option key={version} value={version}>
                    {version}: {entry.split(":").at(-1)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Scope" hint={`Declared scope: ${model.logic_change_scope.type}`}>
            {(p) => (
              <select {...p} value={form.scope} onChange={(e) => set({ scope: e.target.value as Form["scope"] })}>
                <option value="">Use declared scope</option>
                <option value="ALL_HISTORY">Override: all history</option>
                <option value="FROM_EFFECTIVE_DATE">Override: from an effective date</option>
                <option value="EXPLICIT_PARTITION_RANGE">Override: explicit partition range</option>
              </select>
            )}
          </Field>
          {(form.scope === "FROM_EFFECTIVE_DATE" || form.scope === "EXPLICIT_PARTITION_RANGE") && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field
                label={form.scope === "FROM_EFFECTIVE_DATE" ? "Effective from" : "Range start"}
                error={shown.scopeStart}
              >
                {(p) => (
                  <input
                    {...p}
                    type="date"
                    className="w-full"
                    value={form.scopeStart}
                    onChange={(e) => set({ scopeStart: e.target.value })}
                  />
                )}
              </Field>
              {form.scope === "EXPLICIT_PARTITION_RANGE" && (
                <Field label="Range end" error={shown.scopeEnd}>
                  {(p) => (
                    <input
                      {...p}
                      type="date"
                      className="w-full"
                      value={form.scopeEnd}
                      onChange={(e) => set({ scopeEnd: e.target.value })}
                    />
                  )}
                </Field>
              )}
            </div>
          )}
          {form.scope && (
            <Field label="Why override the declared scope" error={shown.scopeReason} hint="Stored in the audit trail">
              {(p) => (
                <textarea
                  {...p}
                  rows={2}
                  className="w-full"
                  value={form.scopeReason}
                  onChange={(e) => set({ scopeReason: e.target.value })}
                />
              )}
            </Field>
          )}
        </>
      )}

      <Field label="Reason" error={shown.reason} hint="Why this change was made">
        {(p) => (
          <textarea
            {...p}
            rows={2}
            className="w-full"
            value={form.reason}
            onChange={(e) => set({ reason: e.target.value })}
          />
        )}
      </Field>

      <fieldset>
        <legend className="font-medium">Planning mode</legend>
        <div className="flex flex-wrap gap-x-4">
          {(["NORMAL", "CONSERVATIVE"] as const).map((m) => (
            <label key={m} className="flex items-center gap-1">
              <input type="radio" name="mode" checked={mode === m} onChange={() => onMode(m)} />
              {m === "NORMAL" ? "Normal" : "Conservative (widen, do not narrow)"}
            </label>
          ))}
        </div>
      </fieldset>

      <button type="submit" className="btn btn-primary" disabled={busy}>
        {busy ? "Creating plan" : "Create plan"}
      </button>
      {touched && Object.keys(errors).length > 0 && (
        <p role="alert" className="text-bad">
          Fix the fields marked above.
        </p>
      )}
    </form>
  );
}
