import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Confidence, RunState } from "../api/types";
import { sentence, short } from "../lib/format";

export function Page({ title, actions, children }: { title: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h1 className="break-all">{title}</h1>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children}
    </div>
  );
}

export function Panel({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="min-w-0 rounded border border-line bg-surface p-3 sm:p-4">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3">
        <h2 id={id}>{title}</h2>
        {note && <p className="text-dim text-xs">{note}</p>}
      </div>
      {children}
    </section>
  );
}

/** Wide tables scroll inside their panel rather than stretching the page. */
export function Table({ head, children, label }: { head: ReactNode[]; children: ReactNode; label: string }) {
  return (
    <div className="overflow-x-auto" role="region" aria-label={`${label}, table`} tabIndex={0}>
      <table>
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={i} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div role="alert" className="border-bad flex flex-wrap items-center gap-3 rounded border-l-4 bg-sunken px-3 py-2">
      <span className="break-words">
        <strong>Error{error instanceof ApiError && error.status ? ` (${error.code})` : ""}:</strong> {message}
      </span>
      {retry && (
        <button type="button" className="btn" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  );
}

export const Loading = () => (
  <p role="status" className="text-dim">
    Loading
  </p>
);

export const Empty = ({ children }: { children: ReactNode }) => <p className="text-dim">{children}</p>;

export function Loaded<T>({
  state,
  children,
}: {
  state: { data?: T; error?: Error; reload: () => void };
  children: (data: T) => ReactNode;
}) {
  return (
    <>
      <ErrorNote error={state.error} retry={state.reload} />
      {state.data !== undefined ? children(state.data) : !state.error && <Loading />}
    </>
  );
}

export function Notice({
  tone,
  title,
  children,
}: {
  tone: "warn" | "bad" | "good";
  title: string;
  children?: ReactNode;
}) {
  const border = { warn: "border-warn", bad: "border-bad", good: "border-good" }[tone];
  return (
    <div
      role={tone === "bad" ? "alert" : "status"}
      className={`${border} rounded border border-l-4 bg-surface px-3 py-2`}
    >
      <strong>{title}</strong>
      {children && <div>{children}</div>}
    </div>
  );
}

const Tag = ({ tone, mark, children }: { tone: string; mark: string; children: ReactNode }) => (
  <span
    className={`${tone} inline-flex items-center gap-1 whitespace-nowrap rounded-sm border border-current px-1.5 text-xs font-semibold`}
  >
    <span aria-hidden="true">{mark}</span>
    {children}
  </span>
);

export function ConfidenceTag({ value }: { value: Confidence }) {
  return value === "EXACT_WITHIN_CONTRACT" ? (
    <Tag tone="text-good" mark="=">
      Exact within contract
    </Tag>
  ) : (
    <Tag tone="text-warn" mark="≥">
      Conservative
    </Tag>
  );
}

const STATE_STYLE: Partial<Record<RunState, [string, string]>> = {
  PUBLISHED: ["text-good", "✓"],
  READY_TO_PUBLISH: ["text-accent", "◆"],
  FAILED: ["text-bad", "✕"],
  STALE: ["text-warn", "!"],
  REJECTED: ["text-bad", "⊘"],
  CANCELLED: ["text-dim", "⊘"],
};

export function StateTag({ state }: { state: RunState }) {
  const [tone, mark] = STATE_STYLE[state] ?? ["text-ink", "…"];
  return (
    <Tag tone={tone} mark={mark}>
      {sentence(state)}
    </Tag>
  );
}

export function Verdict({ ok, yes = "Passed", no = "Failed" }: { ok: boolean; yes?: string; no?: string }) {
  return (
    <Tag tone={ok ? "text-good" : "text-bad"} mark={ok ? "✓" : "✕"}>
      {ok ? yes : no}
    </Tag>
  );
}

export function Hash({ value }: { value: string | null | undefined }) {
  return value ? <code title={value}>{short(value)}</code> : <span className="text-dim">none</span>;
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[repeat(auto-fit,minmax(11rem,1fr))] gap-x-4 gap-y-2">
      {items.map(([term, value]) => (
        <div key={term} className="min-w-0">
          <dt className="text-dim text-xs">{term}</dt>
          <dd className="break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Pager({
  offset,
  limit,
  total,
  onChange,
}: {
  offset: number;
  limit: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (total <= limit) return <p className="text-dim mt-2 text-xs">{total} total</p>;
  return (
    <nav aria-label="Pagination" className="mt-2 flex flex-wrap items-center gap-2">
      <button
        type="button"
        className="btn"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - limit))}
      >
        Previous
      </button>
      <button type="button" className="btn" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>
        Next
      </button>
      <span className="text-dim text-xs">
        {offset + 1} to {Math.min(total, offset + limit)} of {total}
      </span>
    </nav>
  );
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal?.();
    return () => dialog?.close?.();
  }, []);
  return (
    <dialog ref={ref} aria-labelledby={id} onClose={onClose}>
      <h2 id={id} className="mb-2">
        {title}
      </h2>
      {children}
    </dialog>
  );
}

/** One mutation at a time, with its error kept for display. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(undefined);
    try {
      await action();
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}
