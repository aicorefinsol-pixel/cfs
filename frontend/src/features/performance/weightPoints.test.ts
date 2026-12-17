import { describe, expect, it } from "vitest";

import { weightPoints } from "./labels";

describe("weightPoints (KRA line weights, 0.125 steps)", () => {
  it("keeps two decimals for exact values so existing screens read the same", () => {
    expect(weightPoints("3.00")).toBe("3.00");
    expect(weightPoints("0.50")).toBe("0.50");
    expect(weightPoints("1.5")).toBe("1.50");
  });
  it("shows the third decimal when it is needed and never rounds it away", () => {
    expect(weightPoints("0.125")).toBe("0.125");
    expect(weightPoints("0.375")).toBe("0.375");
  });
  it("shows a dash for empty or invalid values", () => {
    expect(weightPoints(null)).toBe("—");
    expect(weightPoints("")).toBe("—");
    expect(weightPoints("abc")).toBe("—");
  });
});
