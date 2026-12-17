/** The business date is the IST date whatever the machine's zone (the suite also runs with TZ set
 * to UTC, Asia/Kolkata and America/Los_Angeles): the UTC date is a day behind between 00:00 and
 * 05:30 IST, which is the window a UTC-based "today" got wrong. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { istToday } from "./businessDate";

describe("istToday (the IST business date)", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("is already the next day just after IST midnight, while the UTC date is still the day before", () => {
    const boundary = new Date("2026-11-11T19:00:00Z"); // 00:30 IST on 12 Nov
    expect(boundary.toISOString().slice(0, 10)).toBe("2026-11-11"); // what the old helper returned
    expect(istToday(boundary)).toBe("2026-11-12");
  });

  it("changes exactly at IST midnight (18:30 UTC)", () => {
    expect(istToday(new Date("2026-11-11T18:29:59.999Z"))).toBe("2026-11-11");
    expect(istToday(new Date("2026-11-11T18:30:00Z"))).toBe("2026-11-12");
  });

  it("agrees with the UTC date during an ordinary IST day", () => {
    const daytime = new Date("2026-11-12T06:00:00Z"); // 11:30 IST
    expect(istToday(daytime)).toBe("2026-11-12");
    expect(daytime.toISOString().slice(0, 10)).toBe("2026-11-12");
  });

  it("uses the current clock by default", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-11T19:00:00Z"));
    expect(istToday()).toBe("2026-11-12");
    vi.setSystemTime(new Date("2026-11-12T06:00:00Z"));
    expect(istToday()).toBe("2026-11-12");
  });
});
