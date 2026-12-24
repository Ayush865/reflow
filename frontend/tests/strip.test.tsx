import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PlanDocument, PlanModel } from "../src/api/types";
import PartitionStrip from "../src/features/plan/PartitionStrip";
import { cells, expand, rows, tally } from "../src/features/plan/strip";
import plan from "./fixtures/plan.json";

const document = plan.document as unknown as PlanDocument;
const model = (id: string) => document.models.find((m) => m.model_id === id) as PlanModel;

describe("partition strip logic", () => {
  it("expands ranges at each grain", () => {
    expect(expand({ grain: "date", count: 3, ranges: [["2026-09-29", "2026-10-01"]] })).toEqual([
      "2026-09-29",
      "2026-09-30",
      "2026-10-01",
    ]);
    expect(expand({ grain: "week", count: 2, ranges: [["2026-09-28", "2026-10-05"]] })).toEqual([
      "2026-09-28",
      "2026-10-05",
    ]);
    expect(expand({ grain: "month", count: 3, ranges: [["2026-11-01", "2027-01-01"]] })).toEqual([
      "2026-11-01",
      "2026-12-01",
      "2027-01-01",
    ]);
    expect(expand({ grain: "quarter", count: 2, ranges: [["2026-10-01", "2027-01-01"]] })).toEqual([
      "2026-10-01",
      "2027-01-01",
    ]);
    expect(expand({ grain: "unpartitioned", count: 1, ranges: [["*", "*"]] })).toEqual(["*"]);
  });

  it("marks rebuild, read and untouched days from the real plan", () => {
    const daily = cells(model("gold.daily_customer_revenue"), document);
    expect(daily).toHaveLength(91);
    expect(daily.filter((c) => c.state === "rebuild").map((c) => c.partition)).toEqual([
      "2026-10-01",
      "2026-10-05",
      "2026-10-20",
    ]);
    // The rolling window reads 09-02 to 11-18, less the three rewritten days.
    expect(tally(daily)).toEqual({ rebuild: 3, read: 75, untouched: 13 });
    expect(rows(daily, "date").map((r) => r.label)).toEqual(["2026-09", "2026-10", "2026-11"]);
  });

  it("separates partitions the strategy rewrites beyond the write set", () => {
    const wide: PlanModel = {
      ...model("gold.monthly_region_revenue"),
      rewrite: model("gold.monthly_region_revenue").known,
    };
    expect(tally(cells(wide, document))).toEqual({ rebuild: 1, extra: 2 });
  });

  it("marks a changed source", () => {
    expect(cells(model("silver.customers"), document)).toEqual([{ partition: "*", state: "changed" }]);
  });
});

describe("partition strip", () => {
  it("has one tab stop, moves with arrows and reports selection", () => {
    const onSelect = vi.fn();
    render(<PartitionStrip model={model("gold.daily_customer_revenue")} document={document} onSelect={onSelect} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(91);
    expect(buttons.filter((b) => b.tabIndex === 0).map((b) => b.getAttribute("aria-label"))).toEqual([
      "2026-10-01, must rebuild",
    ]);
    const first = screen.getByRole("button", { name: "2026-10-01, must rebuild" });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(window.document.activeElement?.getAttribute("data-partition")).toBe("2026-10-02");
    fireEvent.click(window.document.activeElement as Element);
    expect(onSelect).toHaveBeenCalledWith("2026-10-02");
    expect(screen.getByText(/91 days: 3 must rebuild, 75 read only, 13 left alone/)).toBeTruthy();
  });

  it("pages a history of three years of days instead of rendering it all", () => {
    const long = { grain: "date" as const, count: 1095, ranges: [["2024-01-01", "2026-12-31"] as [string, string]] };
    const base = model("gold.daily_customer_revenue");
    render(<PartitionStrip model={{ ...base, known: long }} document={document} onSelect={() => {}} />);
    expect(screen.getAllByRole("button").length).toBeLessThan(760);
    expect(screen.getByRole("button", { name: "Earlier" })).toBeTruthy();
  });
});
