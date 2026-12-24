import { describe, expect, it } from "vitest";
import type { ChangeRequest, Lineage, ModelList } from "../src/api/types";
import { EMPTY_FORM, build, defaultKeyColumns, fromChange, sourcesFor, type Form } from "../src/features/change/form";
import lineage from "./fixtures/lineage.json";
import models from "./fixtures/models.json";

const list = (models as unknown as ModelList).models;
const model = (id: string) => list.find((m) => m.model_id === id)!;
const form = (patch: Partial<Form>): Form => ({ ...EMPTY_FORM, reason: "because", ...patch });

describe("change form", () => {
  const cases: ChangeRequest[] = [
    {
      change_type: "DIMENSION_ATTRIBUTE_CORRECTION",
      source_model: "silver.customers",
      reason: "because",
      changed_keys: [{ customer_id: "C101" }],
      changed_columns: ["region"],
    },
    {
      change_type: "BUSINESS_KEY_CORRECTION",
      source_model: "silver.customers",
      reason: "because",
      changed_keys: [{ customer_id: "C101" }, { customer_id: "C102" }],
    },
    {
      change_type: "SOURCE_PARTITION_CORRECTION",
      source_model: "silver.orders",
      reason: "because",
      changed_partitions: [{ start: "2026-10-10", end: "2026-10-10" }],
    },
    {
      change_type: "LATE_ARRIVING_DATA",
      source_model: "silver.orders",
      reason: "because",
      changed_partitions: [{ start: "2026-12-01", end: "2026-12-02" }],
    },
    {
      change_type: "TRANSFORMATION_LOGIC_CHANGE",
      source_model: "gold.daily_customer_revenue",
      reason: "because",
      target_logic_version: 2,
    },
    { change_type: "SCHEMA_CHANGE", source_model: "silver.orders", reason: "because", changed_columns: ["status"] },
  ];
  it.each(cases)("round-trips the payload for $change_type with only its own fields", (change) => {
    expect(build(fromChange(change), model(change.source_model))).toEqual({ change, errors: {} });
  });

  it("builds a scope override and requires a real reason for it", () => {
    const base = {
      changeType: "TRANSFORMATION_LOGIC_CHANGE" as const,
      logicVersion: "2",
      scope: "FROM_EFFECTIVE_DATE" as const,
      scopeStart: "2026-10-01",
    };
    const target = model("gold.daily_customer_revenue");
    expect(build(form({ ...base, scopeReason: "short" }), target).errors.scopeReason).toBeTruthy();
    expect(build(form({ ...base, scopeReason: "only new data matters" }), target).change?.scope_override).toEqual({
      scope: { type: "FROM_EFFECTIVE_DATE", effective_from: "2026-10-01" },
      reason: "only new data matters",
    });
  });

  it("rejects missing and out-of-range input", () => {
    expect(build(form({}), undefined).errors.sourceModel).toBeTruthy();
    const orders = model("silver.orders");
    const partition = { changeType: "SOURCE_PARTITION_CORRECTION" as const };
    expect(build(form({ ...partition, start: "2026-08-01", end: "2026-08-01" }), orders).errors.start).toContain(
      "2026-09-01",
    );
    expect(build(form({ ...partition, start: "2026-10-02", end: "2026-10-01" }), orders).errors.end).toBeTruthy();
    const dimension = build(form({ reason: "x" }), model("silver.customers"));
    expect(Object.keys(dimension.errors).sort()).toEqual(["columns", "keys", "reason"]);
    expect(
      build(
        form({ changeType: "TRANSFORMATION_LOGIC_CHANGE", logicVersion: "9" }),
        model("gold.daily_customer_revenue"),
      ).errors.logicVersion,
    ).toBeTruthy();
  });

  it("requires month partitions to start on the first day", () => {
    const monthly = model("gold.monthly_region_revenue");
    expect(
      build(form({ changeType: "SOURCE_PARTITION_CORRECTION", start: "2026-10-02", end: "2026-10-02" }), monthly).errors
        .start,
    ).toContain("first day of the month");
  });

  it("types numeric key components and demands every column", () => {
    const customers = {
      ...model("silver.customers"),
      columns: [
        { name: "a", type: "long", nullable: false },
        { name: "b", type: "string", nullable: false },
      ],
    };
    const base = { keyColumns: ["a", "b"], columns: ["b"] };
    expect(build(form({ ...base, keys: "7, x" }), customers).change?.changed_keys).toEqual([{ a: 7, b: "x" }]);
    expect(build(form({ ...base, keys: "seven, x" }), customers).errors.keys).toContain("whole number");
    expect(build(form({ ...base, keys: "7" }), customers).errors.keys).toContain("give 2 values");
  });

  it("offers only logic-bearing models for logic changes and defaults keys to the join column", () => {
    expect(sourcesFor("TRANSFORMATION_LOGIC_CHANGE", list).every((m) => Object.keys(m.logic_versions).length)).toBe(
      true,
    );
    expect(defaultKeyColumns(model("silver.customers"), lineage as unknown as Lineage)).toEqual(["customer_id"]);
  });
});
