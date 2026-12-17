import { describe, expect, it } from "vitest";

import { averageAttendees, fileSize, leadToAppointment, monthLabel, stateColor } from "./format";

describe("hr performance formatting", () => {
  it("labels months", () => {
    expect(monthLabel(2026, 12)).toBe("December 2026");
    expect(monthLabel(2027, 1)).toBe("January 2027");
  });
  it("shows a dash instead of dividing by zero", () => {
    expect(averageAttendees(0, 0)).toBe("—");
    expect(leadToAppointment(0, 0)).toBe("—");
  });
  it("computes display averages", () => {
    expect(averageAttendees(90, 3)).toBe("30.0");
    expect(leadToAppointment(3, 8)).toBe("37.5%");
  });
  it("formats sizes and state colours", () => {
    expect(fileSize(2048)).toBe("2 KB");
    expect(fileSize(5 * 1048576)).toBe("5.0 MB");
    expect(stateColor("APPROVED")).toBe("success");
    expect(stateColor("REJECTED")).toBe("error");
  });
});
