import {
  screen,
  waitFor,
  waitForElementToBeRemoved,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { Responsibility } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const OPS = { id: 1, code: "OPS", name: "Operations" };
const RAHUL = { id: 10, full_name: "Rahul Sharma", department: OPS };

function responsibility(overrides: Partial<Responsibility> = {}): Responsibility {
  return {
    id: 1, code: "FEED_UPLOAD", name: "Feed Upload", description: "", department: OPS,
    category: { id: 3, code: "OPERATIONS", name: "Operations" }, template: null, priority: "MEDIUM",
    is_active: true, current_owner: null, version: 1, created_at: "", updated_at: "",
    active_schedule_count: 1, can_manage: true, ...overrides,
  };
}

describe("Responsibilities", () => {
  // Locked rule A: HR / Admin assign owners (this flow was the Operations Manager's before).
  it("lists responsibilities, assigns an owner and shows the history", async () => {
    let assigned: Record<string, unknown> | null = null;
    const employeeQueries: URL[] = [];
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility({ can_manage_owner: true })])),
      http.get("*/api/v1/employees/", ({ request }) => {
        employeeQueries.push(new URL(request.url));
        return HttpResponse.json({ count: 1, next: null, previous: null, results: [{ ...RAHUL, email: "", is_active: true }] });
      }),
      http.post("*/api/v1/responsibilities/1/owners/", async ({ request }) => {
        assigned = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          id: 2, employee: RAHUL, effective_from: "2026-10-10", effective_to: null, note: "",
          assigned_by: { id: 1, email: "", full_name: "" }, created_at: "", transferred_tasks: [], today_generation: [],
        }, { status: 201 });
      }),
      http.get("*/api/v1/responsibilities/1/owners/", () => HttpResponse.json([
        { id: 1, employee: RAHUL, effective_from: "2026-10-01", effective_to: "2026-10-09", note: "", assigned_by: { id: 1, email: "", full_name: "" }, created_at: "" },
      ])),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Feed Upload")).toBeInTheDocument();
    expect(within(table).getByText("No owner")).toBeInTheDocument();

    await userEvent.click(within(table).getByRole("button", { name: "Change owner" }));
    const dialog = await screen.findByRole("dialog", { name: "Owner of Feed Upload" });
    await userEvent.click(within(dialog).getByRole("combobox", { name: "New owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Rahul Sharma (OPS)" }));
    await userEvent.type(within(dialog).getByLabelText("Owner from"), "2026-10-10");
    await userEvent.click(within(dialog).getByRole("button", { name: "Assign owner" }));
    await waitFor(() => expect(assigned).toEqual({ employee: 10, effective_from: "2026-10-10", note: "" }));
    await waitForElementToBeRemoved(dialog);
    // Locked rule B: only employees of the responsibility's department are offered.
    expect(employeeQueries.length).toBeGreaterThan(0);
    expect(employeeQueries.every((u) => u.searchParams.get("department") === "1")).toBe(true);
    expect(await screen.findByText("Rahul Sharma is the owner from 10 Oct 2026.")).toBeInTheDocument();

    await userEvent.click(within(table).getByRole("button", { name: "History" }));
    const history = await screen.findByRole("dialog", { name: "Ownership history — Feed Upload" });
    expect(await within(history).findByText("09 Oct 2026")).toBeInTheDocument();
  });

  it("lets HR manage responsibilities organisation-wide (Phase A)", async () => {
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility({
        can_manage_owner: true,
        current_owner: { id: 1, employee: RAHUL, effective_from: "2026-10-01", effective_to: null, note: "", assigned_by: { id: 1, email: "", full_name: "" }, created_at: "" },
      })])),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Rahul Sharma")).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Change owner" })).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Add schedule" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add responsibility" })).toBeInTheDocument();
  });

  it("gives an Operations Manager no owner change, but keeps their other actions", async () => {
    server.use(
      signedInAs("Operations Manager"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility({ can_manage_owner: false })])),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Feed Upload")).toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: "Change owner" })).not.toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Add schedule" })).toBeInTheDocument();
  });

  it("reports what happened to today's work after an owner change", async () => {
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility({ can_manage_owner: true })])),
      http.get("*/api/v1/employees/", () => HttpResponse.json({ count: 1, next: null, previous: null, results: [{ ...RAHUL, email: "", is_active: true }] })),
      http.post("*/api/v1/responsibilities/1/owners/", () => HttpResponse.json({
        id: 2, employee: RAHUL, effective_from: "2026-10-05", effective_to: null, note: "",
        assigned_by: { id: 1, email: "", full_name: "" }, created_at: "",
        transferred_tasks: [{ id: 7, reference: "T-000007", title: "Feed Upload — 05 Oct 2026" }],
        today_generation: [{ schedule_id: 4, occurrence_date: "2026-10-05", result: "skipped",
          detail: "The responsible employee (Old Owner) is inactive." }],
      }, { status: 201 })),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    await userEvent.click(await within(table).findByRole("button", { name: "Change owner" }));
    const dialog = await screen.findByRole("dialog", { name: "Owner of Feed Upload" });
    await userEvent.click(within(dialog).getByRole("combobox", { name: "New owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Rahul Sharma (OPS)" }));
    await userEvent.type(within(dialog).getByLabelText("Owner from"), "2026-10-05");
    await userEvent.click(within(dialog).getByRole("button", { name: "Assign owner" }));
    const notice = await screen.findByText(/Today's open task T-000007 moved to them/);
    expect(notice).toHaveTextContent("Today's task was skipped: The responsible employee (Old Owner) is inactive. See the schedule's occurrences.");
    expect(notice.closest("[role='alert']")).toHaveClass("MuiAlert-standardWarning");
  });

  it("is not available to an employee", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/responsibilities");
    expect(await screen.findByRole("heading", { name: /don't have access/i })).toBeInTheDocument();
  });
});

describe("Schedules", () => {
  it("shows the occurrence ledger with a result filter", async () => {
    const seen: URL[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/recurring-schedules/", () => HttpResponse.json([])),
      http.get("*/api/v1/schedule-occurrences/", ({ request }) => {
        seen.push(new URL(request.url));
        return HttpResponse.json({ count: 1, next: null, previous: null, results: [{
          id: 1, schedule: 1, schedule_title: "Feed Upload", responsibility: { id: 1, code: "FEED_UPLOAD", name: "Feed Upload" },
          occurrence_date: "2026-10-05", status: "SKIPPED", task: null, assignee: null, generated_at: null,
          detail: "No responsible employee is configured for this date.", created_at: "",
        }] });
      }),
    );
    renderApp("/schedules");
    await userEvent.click(await screen.findByRole("tab", { name: "Occurrences" }));
    const table = await screen.findByRole("table", { name: "Occurrences" });
    expect(await within(table).findByText("SKIPPED")).toBeInTheDocument();
    expect(within(table).getByText("No responsible employee is configured for this date.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: "Result" }));
    await userEvent.click(await screen.findByRole("option", { name: "MISSED" }));
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("status")).toBe("MISSED"));
  });
});

describe("Company calendar", () => {
  it("lets HR add and remove holidays from the month grid", async () => {
    const now = new Date(); const Y = now.getFullYear(), M = now.getMonth() + 1;
    const pad = (n: number) => String(n).padStart(2, "0");
    const dayOf = (i: number) => ({ date: `${Y}-${pad(M)}-${pad(i)}`, weekday: 0, working: true, status: "WORKING" as const, base_working: true, entry_id: null as number | null, name: "", kind: null as null | "HOLIDAY", saturday_occurrence: null });
    const days = Array.from({ length: new Date(Y, M, 0).getDate() }, (_, i) => dayOf(i + 1));
    days[19] = { ...days[19], status: "HOLIDAY" as never, working: false, entry_id: 7, name: "Diwali", kind: "HOLIDAY" };
    let added: Record<string, unknown> | null = null;
    let removed = false;
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/calendars/company/month/", () => HttpResponse.json({
        year: Y, month: M, saturdays_in_month: 4, saturday_rule: "rule", counts: { working: 25, holidays: 1, special_working_days: 0, weekly_off: 4 }, days, upcoming: [],
      })),
      http.post("*/api/v1/calendars/company/days/", async ({ request }) => {
        added = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 8, date: days[9].date, kind: "HOLIDAY", name: "Govardhan Puja", rescheduled: null }, { status: 201 });
      }),
      http.delete("*/api/v1/calendars/company/days/7/", () => { removed = true; return HttpResponse.json({ rescheduled: null }); }),
    );
    renderApp("/admin/calendar");
    await userEvent.click((await screen.findAllByRole("gridcell", { name: /Holiday, Diwali/ }))[0]);
    await userEvent.click(await screen.findByRole("button", { name: "Remove" }));
    await waitFor(() => expect(removed).toBe(true));
    await userEvent.click((await screen.findAllByRole("gridcell", { name: new RegExp(`${pad(10)}.*Working`) }))[0]);
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Name"), "Govardhan Puja");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(added).toEqual({ date: days[9].date, kind: "HOLIDAY", name: "Govardhan Puja" }));
  });
});
