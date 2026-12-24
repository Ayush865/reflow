import { useRef, useState, type KeyboardEvent } from "react";
import type { PlanDocument, PlanModel } from "../../api/types";
import { count, grainNoun } from "../../lib/format";
import { CELL_LABEL, cells, rows, tally, type CellState } from "./strip";

const ROWS_PER_PAGE = 24;
const ORDER: CellState[] = ["rebuild", "extra", "changed", "read", "untouched"];

export function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {ORDER.map((state) => (
        <li key={state} className="flex items-center gap-1.5">
          <span className={`cell cell-${state}`} aria-hidden="true" />
          {CELL_LABEL[state]}
        </li>
      ))}
    </ul>
  );
}

interface Props {
  model: PlanModel;
  document: PlanDocument;
  selected?: string;
  onSelect: (partition: string) => void;
}

export default function PartitionStrip({ model, document, selected, onSelect }: Props) {
  const all = cells(model, document);
  const grid = rows(all, model.known.grain);
  const firstHit = grid.findIndex((r) => r.cells.some((c) => c.state === "rebuild"));
  const [page, setPage] = useState(() => Math.max(0, Math.floor(firstHit / ROWS_PER_PAGE)));
  const [focus, setFocus] = useState<string>();
  const host = useRef<HTMLDivElement>(null);
  const visible = grid.slice(page * ROWS_PER_PAGE, (page + 1) * ROWS_PER_PAGE);
  const flat = visible.flatMap((r) => r.cells);
  const tabStop =
    flat.find((c) => c.partition === focus)?.partition ??
    flat.find((c) => c.state === "rebuild")?.partition ??
    flat[0]?.partition;
  const pages = Math.ceil(grid.length / ROWS_PER_PAGE);
  const counts = tally(all);

  const move = (event: KeyboardEvent<HTMLButtonElement>, row: number, column: number) => {
    const index = flat.findIndex((c) => c.partition === visible[row]?.cells[column]?.partition);
    const inRow = (r: number) => visible[r]?.cells[Math.min(column, (visible[r]?.cells.length ?? 1) - 1)];
    const target = {
      ArrowLeft: flat[index - 1],
      ArrowRight: flat[index + 1],
      ArrowUp: inRow(row - 1),
      ArrowDown: inRow(row + 1),
      Home: visible[row]?.cells[0],
      End: visible[row]?.cells.at(-1),
    }[event.key];
    if (!target) return;
    event.preventDefault();
    setFocus(target.partition);
    host.current?.querySelector<HTMLButtonElement>(`[data-partition="${target.partition}"]`)?.focus();
  };

  return (
    <div>
      <p className="text-dim text-xs">
        {count(all.length)} {grainNoun(model.known.grain, all.length)}:{" "}
        {ORDER.filter((s) => counts[s])
          .map((s) => `${counts[s]} ${CELL_LABEL[s]}`)
          .join(", ")}
      </p>
      <div
        ref={host}
        role="group"
        aria-label={`Partitions of ${model.model_id}. Arrow keys move, Enter explains.`}
        className="mt-1 py-1"
      >
        {visible.map((row, r) => (
          <div key={row.label} className="flex items-center gap-2 py-px">
            <span className="text-dim w-14 flex-none text-xs">{row.label}</span>
            <div className={`flex min-w-0 flex-wrap gap-px ${model.known.grain === "unpartitioned" ? "flex-1" : ""}`}>
              {row.cells.map((cell, c) => {
                const name = cell.partition === "*" ? "whole table" : cell.partition;
                const label = `${name}, ${CELL_LABEL[cell.state]}`;
                return (
                  <button
                    key={cell.partition}
                    type="button"
                    data-partition={cell.partition}
                    className={`cell cell-${cell.state} ${cell.partition === "*" ? "cell-wide" : ""}`}
                    aria-label={label}
                    aria-pressed={selected === cell.partition}
                    title={label}
                    tabIndex={cell.partition === tabStop ? 0 : -1}
                    onFocus={() => setFocus(cell.partition)}
                    onKeyDown={(e) => move(e, r, c)}
                    onClick={() => onSelect(cell.partition)}
                  />
                );
              })}
            </div>
          </div>
        ))}
      </div>
      {pages > 1 && (
        <div className="mt-1 flex items-center gap-2 text-xs">
          <button type="button" className="btn" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Earlier
          </button>
          <button type="button" className="btn" disabled={page === pages - 1} onClick={() => setPage(page + 1)}>
            Later
          </button>
          <span className="text-dim">
            {visible[0]?.label} to {visible.at(-1)?.label}
          </span>
        </div>
      )}
    </div>
  );
}
