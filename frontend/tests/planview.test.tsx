import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import type { Lineage, Plan } from "../src/api/types";
import PlanView from "../src/features/plan/PlanView";
import lineage from "./fixtures/lineage.json";
import fixture from "./fixtures/plan.json";

const exact = { ...(fixture as unknown as Plan), stale: false, stale_reasons: [] };
const view = (plan: Plan) =>
  render(
    <MemoryRouter>
      <PlanView plan={plan} lineage={lineage as unknown as Lineage} />
    </MemoryRouter>,
  );

describe("plan view", () => {
  it("shows an exact plan with read and write sets, the index and estimates", () => {
    view(exact);
    expect(screen.getAllByText("Exact within contract").length).toBeGreaterThan(0);
    expect(screen.queryByText("Conservative")).toBeNull();
    expect(screen.queryByText("Stale plan")).toBeNull();
    expect(
      within(screen.getByRole("region", { name: "Write set, table" })).getAllByText("gold.customer_revenue_30d").length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Read set" })).toBeTruthy();
    expect(screen.getByText("Fresh, used")).toBeTruthy();
    expect(screen.getByText("All figures are estimates made before running.")).toBeTruthy();
  });

  it("shows a conservative, stale plan plainly", () => {
    const document = structuredClone(exact.document);
    document.confidence = "CONSERVATIVE";
    document.warnings = ["The index on silver.orders is stale."];
    Object.assign(document.indexes[0]!, { used: false, problem: "the table has a newer snapshot" });
    view({ ...exact, document, stale: true, stale_reasons: ["Production has changed since this plan was made."] });
    expect(screen.getByText("Conservative")).toBeTruthy();
    expect(screen.getByText("Conservative plan")).toBeTruthy();
    expect(screen.queryByText("Exact within contract")).toBeNull();
    expect(screen.getByText("Stale plan")).toBeTruthy();
    expect(screen.getByText("The index on silver.orders is stale.")).toBeTruthy();
    expect(screen.getByText(/Why unused: the table has a newer snapshot/)).toBeTruthy();
  });
});
