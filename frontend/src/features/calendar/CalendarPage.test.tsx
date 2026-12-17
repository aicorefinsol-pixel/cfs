/** Dec 2026: month-grid Company Calendar. HR edits; Admin and Boss read. */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { CalendarDayStatus, CalendarMonth } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const now = new Date();
const Y = now.getFullYear(), M = now.getMonth() + 1;
const days = (): CalendarDayStatus[] => Array.from({ length: new Date(Y, M, 0).getDate() }, (_, i) => {
  const d = new Date(Y, M - 1, i + 1);
  const date = `${Y}-${String(M).padStart(2, "0")}-${String(i + 1).padStart(2, "0")}`;
  const sunday = d.getDay() === 0;
  return { date, weekday: (d.getDay() + 6) % 7, working: !sunday, status: sunday ? "WEEKLY_OFF" : "WORKING", base_working: !sunday, entry_id: null, name: "", kind: null, saturday_occurrence: null } as CalendarDayStatus;
});
const MONTH = (): CalendarMonth => {
  const ds = days();
  ds[9] = { ...ds[9], status: "HOLIDAY", working: false, entry_id: 5, name: "Founders Day", kind: "HOLIDAY" };
  return { year: Y, month: M, saturdays_in_month: 4, saturday_rule: "Sundays off. 4 Saturdays: 1st and 3rd work.", counts: { working: 20, holidays: 1, special_working_days: 0, weekly_off: 4 }, days: ds, upcoming: [{ id: 5, date: ds[9].date, name: "Founders Day", kind: "HOLIDAY" }] };
};

describe("Company calendar", () => {
  it("HR sees the month grid, counts, legend and can open a day to edit it", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/calendars/company/month/", () => HttpResponse.json(MONTH())));
    renderApp("/admin/calendar");
    expect(await screen.findByRole("status", { name: "Month counts" })).toHaveTextContent("Holidays: 1");
    expect(screen.getByLabelText("Legend")).toHaveTextContent("Special working day");
    expect(screen.getByText("Upcoming holidays and special days")).toBeInTheDocument();
    const cell = (await screen.findAllByRole("gridcell", { name: /Holiday, Founders Day/ }))[0];
    await userEvent.click(cell);
    expect(await screen.findByText("Edit calendar day")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument();
  });

  it("Admin reads the calendar but cannot edit it", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/calendars/company/month/", () => HttpResponse.json(MONTH())));
    renderApp("/admin/calendar");
    expect(await screen.findByText(/View only/)).toBeInTheDocument();
    const cell = (await screen.findAllByRole("gridcell", { name: /Holiday, Founders Day/ }))[0];
    await userEvent.click(cell);
    expect(screen.queryByText("Edit calendar day")).not.toBeInTheDocument();
  });

  it("an Employee cannot open it", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/admin/calendar");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
  });
});
