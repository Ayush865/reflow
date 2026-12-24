import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import type { DiffRow } from "../src/api/types";
import { describeExample, RowChanges } from "../src/features/runs/Results";

const row = (partition: string, rows_changed: DiffRow["rows_changed"]): DiffRow => ({
  model_id: "gold.daily",
  partition,
  before: { rows: 900 },
  after: { rows: 900 },
  rows_changed,
});
const none = { removed: 0, added: 0, removed_example: null, added_example: null };
const moved = {
  removed: 1,
  added: 1,
  removed_example: { id: "C101", region: "Kolkata" },
  added_example: { id: "C101", region: null },
};
const cells = () =>
  within(screen.getAllByRole("row")[1] as HTMLElement)
    .getAllByRole("cell")
    .map((c) => c.textContent);

test("a rewritten partition is distinguished from a changed row", () => {
  render(<RowChanges rows={[row("2026-10-01", none), row("2026-10-02", moved)]} />);
  expect(cells()).toEqual(["gold.daily", "2", "1", "1,800", "1", "1", "id=C101: region Kolkata → null"]);
});

test("runs recorded before the measurement say unknown, not zero", () => {
  render(<RowChanges rows={[row("2026-10-01", null)]} />);
  expect(cells().slice(2, 6)).toEqual(["unknown", "900", "unknown", "unknown"]);
});

test("a one-sided change shows the whole row", () => {
  expect(describeExample(null, { id: "C9" })).toBe("added id=C9");
  expect(describeExample({ id: "C9" }, null)).toBe("removed id=C9");
});
