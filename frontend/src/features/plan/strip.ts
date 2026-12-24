import type { Grain, Partitions, PlanDocument, PlanModel } from "../../api/types";

export type CellState = "rebuild" | "extra" | "changed" | "read" | "untouched";

export const CELL_LABEL: Record<CellState, string> = {
  rebuild: "must rebuild",
  extra: "also rewritten by the strategy",
  changed: "changed at source",
  read: "read only",
  untouched: "left alone",
};

export interface Cell {
  partition: string;
  state: CellState;
}

const MONTHS: Partial<Record<Grain, number>> = { month: 1, quarter: 3 };

function next(value: string, grain: Grain): string {
  const date = new Date(`${value}T00:00:00Z`);
  const months = MONTHS[grain];
  if (months) date.setUTCMonth(date.getUTCMonth() + months);
  else date.setUTCDate(date.getUTCDate() + (grain === "week" ? 7 : 1));
  return date.toISOString().slice(0, 10);
}

export function expand(p: Partitions): string[] {
  if (p.grain === "unpartitioned") return p.count ? ["*"] : [];
  const out: string[] = [];
  for (const [start, end] of p.ranges) {
    for (let value = start; value <= end; value = next(value, p.grain)) out.push(value);
  }
  return out;
}

/** One cell per partition that exists or that the plan writes, in partition order. */
export function cells(model: PlanModel, document: PlanDocument): Cell[] {
  const rebuild = new Set(expand(model.write));
  const rewrite = new Set(expand(model.rewrite));
  const changed = new Set(model.is_root && !model.recompute ? expand(model.contract) : []);
  const read = new Set(
    document.models.flatMap((m) =>
      m.reads.filter((r) => r.upstream === model.model_id).flatMap((r) => expand(r.partitions)),
    ),
  );
  const all = new Set([...expand(model.known), ...rewrite, ...rebuild, ...changed]);
  return [...all].sort().map((partition) => ({
    partition,
    state: rebuild.has(partition)
      ? "rebuild"
      : rewrite.has(partition)
        ? "extra"
        : changed.has(partition)
          ? "changed"
          : read.has(partition)
            ? "read"
            : "untouched",
  }));
}

export interface Row {
  label: string;
  cells: Cell[];
}

/** Days group into months and coarser grains into years, so a long history stays scannable. */
export function rows(list: Cell[], grain: Grain): Row[] {
  if (grain === "unpartitioned") return [{ label: "Table", cells: list }];
  const width = grain === "date" ? 7 : 4;
  const out: Row[] = [];
  for (const cell of list) {
    const label = cell.partition.slice(0, width);
    const last = out.at(-1);
    if (last?.label === label) last.cells.push(cell);
    else out.push({ label, cells: [cell] });
  }
  return out;
}

export function tally(list: Cell[]): Partial<Record<CellState, number>> {
  const out: Partial<Record<CellState, number>> = {};
  for (const cell of list) out[cell.state] = (out[cell.state] ?? 0) + 1;
  return out;
}
