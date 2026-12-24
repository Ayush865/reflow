import { describe, expect, it } from "vitest";
import { delta } from "../src/lib/decimal";

describe("decimal delta", () => {
  it("is exact where floating point is not", () => {
    expect(delta("0.10", "0.30")).toBe("+0.20");
    expect(delta("12345678901234567890.01", "12345678901234567890.00")).toBe("-0.01");
    expect(delta("1.5", "1.25")).toBe("-0.25");
    expect(delta(962, 964)).toBe("+2");
    expect(delta("257488.47", "257488.47")).toBe("0");
  });
  it("is unknown when a side is unknown", () => {
    expect(delta(null, "1")).toBeNull();
    expect(delta("1", undefined)).toBeNull();
    expect(delta("n/a", "1")).toBeNull();
  });
});
