import { describe, expect, it } from "vitest";

import { formatValue } from "./rmDaily";

/** The RM KRA percentage unit (30 Oct 2026 audit): backend percentages are percentage points, so
 * the screen shows the value with a "%" and never scales it. */
describe("formatValue", () => {
  it("shows percentage points as they are", () => {
    expect(formatValue("90.0000", "PERCENT")).toBe("90%");
    expect(formatValue("100", "PERCENT")).toBe("100%");
    expect(formatValue("83.3333", "PERCENT")).toBe("83.3%");
    expect(formatValue("0", "PERCENT")).toBe("0%");
  });

  it("does not rescale a small value: 0.9 is 0.9%, 90 is 90% (never 9000%)", () => {
    expect(formatValue("0.9", "PERCENT")).toBe("0.9%");
    expect(formatValue("90", "PERCENT")).not.toContain("9000");
  });

  it("formats money and counts in their own units, and a missing value as a dash", () => {
    expect(formatValue("200000", "INR")).toContain("2,00,000");
    expect(formatValue("5.0000", "COUNT")).toBe("5");
    expect(formatValue(null, "PERCENT")).toBe("—");
    expect(formatValue(undefined, "INR")).toBe("—");
  });
});
