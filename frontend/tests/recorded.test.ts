import { describe, expect, it } from "vitest";
import { answer, recording } from "../src/api/recorded";

describe("the recorded demo", async () => {
  const saved = await recording();
  const get = (path: string) => answer(saved, `/api/v1/${path}`, "GET");

  it("pages and filters lists like the API", () => {
    const all = get("runs?limit=50&offset=0") as { total: number; items: { state: string; run_id: string }[] };
    expect(all.items).toHaveLength(all.total);
    expect(get("runs?limit=1&offset=1")).toEqual({ total: all.total, items: [all.items[1]] });
    const failed = get("runs?limit=50&offset=0&state=FAILED") as typeof all;
    expect(failed.total).toBe(2);
    expect(failed.items.every((r) => r.state === "FAILED")).toBe(true);
  });

  it("returns only log lines that were not seen yet", () => {
    const run = (get("runs?limit=1&offset=0") as { items: { run_id: string }[] }).items[0]?.run_id;
    const lines = get(`runs/${run}/logs?after=0&limit=1000`) as { id: number }[];
    expect(lines.length).toBeGreaterThan(5);
    expect(get(`runs/${run}/logs?after=${lines.at(-1)?.id}&limit=1000`)).toEqual([]);
  });

  it("refuses to change anything", () => {
    expect(() => answer(saved, "/api/v1/runs", "POST")).toThrow(/recording/);
    expect(() => get("runs/run_unknown")).toThrow(/not part/);
  });
});
