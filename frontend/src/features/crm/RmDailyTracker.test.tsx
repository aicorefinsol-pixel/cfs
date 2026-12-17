/** RM daily KPI tracker (24 Oct 2026): the Home widget (RM only) and the daily tracker on My
 * dashboard. All figures come from the mocked API; nothing is computed or invented here. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { RmDayMetric, RmDaySummary, RmSummary } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { formatValue, istToday } from "./rmDaily";

const metric = (code: string, label: string, unit: string, over: Partial<RmDayMetric> = {}): RmDayMetric => ({
  code, label, unit, direction: "HIGHER",
  day: { measurable: true, reason: "", actual: "0.0", na_reason: "", target: null, remaining: null, progress_pct: null, status: "TARGET_NOT_CONFIGURED" },
  month_to_date: { actual: "0.0", na_reason: "", target_to_date: null, monthly_target: null, remaining: null, progress_pct: null, pending: null, status: "TARGET_NOT_CONFIGURED" },
  target: { state: "NO_ACTIVE_PLAN", source: null, override_id: null, basis: null, value: null, note: "" },
  ...over,
});

const R08_TARGETED = metric("RM_R08", "R08 Outbound calls (lead calls + client calls)", "COUNT", {
  day: { measurable: true, reason: "", actual: "12.0", na_reason: "", target: "20.0", remaining: "8.0", progress_pct: "60.0", status: "IN_PROGRESS" },
  month_to_date: { actual: "150.0", na_reason: "", target_to_date: "320.0", monthly_target: "520.0", remaining: "170.0", progress_pct: "46.875", pending: null, status: "IN_PROGRESS" },
  target: { state: "CONFIGURED", source: "PLAN", override_id: null, basis: "PER_WORKING_DAY", value: "20.0", note: "" },
});
const R11_TARGETED = metric("RM_R11", "R11 Meetings (in person / video, one per client per day)", "COUNT", {
  day: { measurable: true, reason: "", actual: "2.0", na_reason: "", target: "2.0", remaining: "0.0", progress_pct: "100.0", status: "ACHIEVED" },
  target: { state: "CONFIGURED", source: "OVERRIDE", override_id: 4, basis: "PER_WORKING_DAY", value: "2.0", note: "" },
});
const R01 = metric("RM_R01", "R01 SIP booked (new monthly SIP instalments, verified)", "INR", {
  day: { measurable: true, reason: "", actual: "50000.0", na_reason: "", target: null, remaining: null, progress_pct: null, status: "MONTHLY_TARGET_ONLY" },
  month_to_date: { actual: "50000.0", na_reason: "", target_to_date: null, monthly_target: "200000.0", remaining: "150000.0", progress_pct: "25.0", pending: null, status: "IN_PROGRESS" },
  target: { state: "CONFIGURED", source: "PLAN", override_id: null, basis: "PER_MONTH", value: "200000.0", note: "" },
});
const R10 = metric("RM_R10", "R10 Lead response within 2 working hours of assignment", "PERCENT", {
  day: { measurable: false, reason: "Response windows can cross days; cases stay pending until judged.", actual: null, na_reason: "", target: null, remaining: null, progress_pct: null, status: "NOT_MEASURED_FOR_DAY" },
});

const summary = (over: Partial<RmDaySummary> = {}): RmDaySummary => ({
  date: istToday(), today: istToday(), timezone: "Asia/Kolkata", period_state: "TODAY", is_working_day: true,
  employed_on_date: true, generated_at: "2026-12-02T10:00:00+05:30",
  month: { year: 2026, month: 12, working_days: 26, eligible_working_days: 26, eligible_working_days_to_date: 16 },
  plan: { state: "ACTIVE", name: "RM KRA", version: 1, reason: "Department + system role default." },
  metrics: [R01, R08_TARGETED, R10, R11_TARGETED],
  activity: {
    lead_calls: { total: 9, distinct_leads: 7, connected: 3, by_outcome: [{ outcome: "NO_ANSWER", label: "No answer", count: 6 }] },
    client_activities: { total: 4, calls: 3, meetings_logged: 2, qualifying_meetings: 2, by_kind: [{ kind: "PHONE_CALL", label: "Phone call", count: 3 }] },
    transactions: { SUBMITTED: 1, VERIFIED: 2, REJECTED: 0, REVERSED: 0 },
  },
  follow_ups: { open_at_start: { due_on_day: 3, overdue: 2 }, action_recorded_on_day: { due_on_day: 2, overdue: 1 }, completion_tracked: false, queue: { overdue: 1, today: 2, upcoming: 4 } },
  ...over,
});

const NO_PLAN = summary({
  plan: { state: "NO_PLAN", name: null, version: null, reason: "No ACTIVE version of RM_KRA covers this day." },
  metrics: [metric("RM_R08", "R08 Outbound calls (lead calls + client calls)", "COUNT", {
    day: { measurable: true, reason: "", actual: "5.0", na_reason: "", target: null, remaining: null, progress_pct: null, status: "TARGET_NOT_CONFIGURED" } })],
});

function serveDay(body: RmDaySummary | ((date: string) => RmDaySummary)) {
  const dates: (string | null)[] = [];
  server.use(http.get("*/api/v1/crm/dashboard/me/day/", ({ request }) => {
    const date = new URL(request.url).searchParams.get("date");
    dates.push(date);
    return HttpResponse.json(typeof body === "function" ? body(date ?? istToday()) : body);
  }));
  return dates;
}

const MONTH: RmSummary = {
  employee: 3, employee_name: "Ravi RM", year: 2026, month: 12, period_state: "CURRENT",
  metrics: [{ code: "RM_R08", label: "R08 Outbound calls", unit: "COUNT", actual: "150", na_reason: "", detail: {} }],
  transactions: { SUBMITTED: 0, VERIFIED: 2, REJECTED: 0, REVERSED: 0 }, open_opportunities: 1, note: "Preview of the month's measured actuals.",
};

describe("Home: RM daily summary widget", () => {
  it("shows today's actual, target, remaining, progress and follow-ups, with a link to My dashboard", async () => {
    const dates = serveDay(summary());
    server.use(signedInAs("Relationship Manager"));
    renderApp("/");
    const widget = await screen.findByRole("region", { name: "My day" });
    const calls = await within(widget).findByRole("region", { name: "Outbound calls today" });
    expect(within(calls).getByLabelText("Outbound calls actual")).toHaveTextContent("12");
    expect(within(calls).getByLabelText("Outbound calls target")).toHaveTextContent("of 20 target");
    expect(within(calls).getByText(/remaining/)).toHaveTextContent("8 remaining");
    expect(within(calls).getByText("In progress")).toBeInTheDocument();
    expect(within(calls).getByRole("progressbar", { name: "Outbound calls progress" })).toHaveAttribute("aria-valuenow", "60");
    const meetings = within(widget).getByRole("region", { name: "Qualifying meetings today" });
    expect(within(meetings).getByText("Achieved")).toBeInTheDocument();
    const followUps = within(widget).getByRole("region", { name: "Lead follow-ups" });
    expect(followUps).toHaveTextContent("3 due today · 2 overdue");
    expect(followUps).toHaveTextContent("3 of 5 with a call logged today");
    expect(followUps).not.toHaveTextContent(/complete/i);
    expect(within(widget).getByRole("link", { name: /Open my dashboard/ })).toHaveAttribute("href", "/crm/my-dashboard");
    expect(dates).toEqual([istToday()]);
  });

  it("explains a missing active target and never shows a target, remaining or green status", async () => {
    serveDay(NO_PLAN);
    server.use(signedInAs("Relationship Manager"));
    renderApp("/");
    const widget = await screen.findByRole("region", { name: "My day" });
    expect(await within(widget).findByText(/No active KRA target is configured for you yet/)).toBeInTheDocument();
    const calls = within(widget).getByRole("region", { name: "Outbound calls today" });
    expect(within(calls).getByLabelText("Outbound calls actual")).toHaveTextContent("5");
    expect(within(calls).getByText("No active target")).toBeInTheDocument();
    expect(within(calls).queryByLabelText("Outbound calls target")).toBeNull();
    expect(within(calls).queryByText(/remaining/)).toBeNull();
    expect(within(calls).queryByRole("progressbar")).toBeNull();
  });

  it("shows the no-employee state from the default API answer", async () => {
    server.use(signedInAs("Relationship Manager"));
    renderApp("/");
    const widget = await screen.findByRole("region", { name: "My day" });
    expect(await within(widget).findByText(/not linked to an employee record, so your daily summary/)).toBeInTheDocument();
  });

  it("shows a server error as an alert", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/dashboard/me/day/", () => HttpResponse.json(
        { code: "calendar_misconfigured", message: "No working window is configured for the company calendar.", fields: {} }, { status: 409 })),
    );
    renderApp("/");
    const widget = await screen.findByRole("region", { name: "My day" });
    expect(await within(widget).findByText(/No working window is configured/)).toBeInTheDocument();
  });

  it("is not shown, and not requested, for other roles", async () => {
    for (const role of ["Employee", "HR", "Admin", "Digital Marketing Executive"] as const) {
      const dates = serveDay(summary());
      server.use(signedInAs(role));
      const { unmount } = renderApp("/");
      await screen.findByRole("heading", { level: 1 });
      expect(screen.queryByRole("region", { name: "My day" })).toBeNull();
      expect(dates).toEqual([]);
      unmount();
    }
  });
});

describe("My dashboard: daily tracker", () => {
  function serveDashboard(day: (date: string) => RmDaySummary) {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json(MONTH)),
    );
    return serveDay(day);
  }

  it("shows the day, daily work, KPI progress with names and units, and keeps the month summary", async () => {
    serveDashboard(() => summary());
    renderApp("/crm/my-dashboard");
    const tracker = await screen.findByRole("region", { name: "Daily tracker" });
    expect(within(tracker).getByText("Today")).toBeInTheDocument();
    await within(tracker).findByRole("region", { name: "Outbound calls today" });
    expect(within(tracker).getByRole("region", { name: "Business verified" })).toHaveTextContent("2");
    expect(within(tracker).getByRole("region", { name: "Lead calls" })).toHaveTextContent("9 logged");
    expect(within(tracker).getByRole("region", { name: "Client activities" })).toHaveTextContent("2 qualifying meetings");
    const table = within(tracker).getByRole("table", { name: "KPI progress" });
    const sip = within(table).getByText("SIP booked").closest("tr") as HTMLElement;
    expect(sip).toHaveTextContent(formatValue("200000.0", "INR"));
    expect(sip).toHaveTextContent(formatValue("150000.0", "INR"));
    expect(sip).toHaveTextContent("Target per month");
    expect(within(table).getByText("Business")).toBeInTheDocument();  // grouped rows
    const calls = within(table).getByText("Outbound calls").closest("tr") as HTMLElement;
    expect(calls).toHaveTextContent("12 of 20");
    expect(calls).toHaveTextContent("320");  // target to date, as reported by the API
    const r10 = within(table).getByText("Lead response in 2 working hours").closest("tr") as HTMLElement;
    expect(r10).toHaveTextContent("Month only");
    expect(r10).toHaveTextContent("—");
    // The existing month view is still there, unchanged.
    const month = screen.getByRole("region", { name: "Month summary" });
    expect(within(month).getByText("R08 Outbound calls")).toBeInTheDocument();
  });

  it("asks the API for the chosen date and marks it as a selected (past) date", async () => {
    const PAST = "2025-06-02";
    const dates = serveDashboard((date) => (date === PAST
      ? summary({ date, period_state: "PAST", follow_ups: { ...summary().follow_ups!, queue: null } })
      : summary()));
    renderApp("/crm/my-dashboard");
    const tracker = await screen.findByRole("region", { name: "Daily tracker" });
    await within(tracker).findByRole("table", { name: "KPI progress" });
    const input = within(tracker).getByLabelText("Date");
    expect(input).toHaveAttribute("max", istToday());
    fireEvent.change(input, { target: { value: PAST } });
    await waitFor(() => expect(dates).toEqual([istToday(), PAST]));
    expect(await within(tracker).findByText("Selected date")).toBeInTheDocument();
    expect(await within(tracker).findByRole("region", { name: "Lead follow-ups" })).toHaveTextContent("due on this day");
    await userEvent.click(within(tracker).getByRole("button", { name: "Back to today" }));
    expect(await within(tracker).findByText("Today")).toBeInTheDocument();
    expect(dates).toEqual([istToday(), PAST]);  // today came from the cache: no second request
  });

  it("renders the future state with no figures", async () => {
    serveDashboard((date) => summary({ date, period_state: "FUTURE", metrics: [], activity: null, follow_ups: null }));
    renderApp("/crm/my-dashboard");
    const tracker = await screen.findByRole("region", { name: "Daily tracker" });
    expect(await within(tracker).findByText(/This date is in the future/)).toBeInTheDocument();
    expect(within(tracker).queryByRole("table")).toBeNull();
  });

  it("shows an empty state when nothing was recorded, without inventing values", async () => {
    serveDashboard(() => summary({
      metrics: [metric("RM_R08", "R08 Outbound calls", "COUNT", { day: { measurable: true, reason: "", actual: null, na_reason: "NO_LOGIN", target: null, remaining: null, progress_pct: null, status: "NOT_APPLICABLE" } })],
      activity: { lead_calls: { total: 0, distinct_leads: 0, connected: 0, by_outcome: [] },
        client_activities: { total: 0, calls: 0, meetings_logged: 0, qualifying_meetings: 0, by_kind: [] },
        transactions: { SUBMITTED: 0, VERIFIED: 0, REJECTED: 0, REVERSED: 0 } },
    }));
    renderApp("/crm/my-dashboard");
    const tracker = await screen.findByRole("region", { name: "Daily tracker" });
    expect(await within(tracker).findByText("No lead calls or client activities were recorded today.")).toBeInTheDocument();
    const calls = within(tracker).getByRole("region", { name: "Outbound calls today" });
    expect(within(calls).getByLabelText("Outbound calls actual")).toHaveTextContent("—");
    expect(within(calls).getByText("Not applicable")).toBeInTheDocument();
  });

  it("shows a loading state before the answer arrives", async () => {
    serveDashboard(() => summary());
    renderApp("/crm/my-dashboard");
    expect(await screen.findByLabelText("Loading daily summary")).toBeInTheDocument();
    await screen.findByRole("table", { name: "KPI progress" });
  });
});

describe("formatting", () => {
  it("uses the metric's unit", () => {
    expect(formatValue("150000.0", "INR")).toBe("₹1,50,000");
    expect(formatValue("95.5", "PERCENT")).toBe("95.5%");
    expect(formatValue("12.0", "COUNT")).toBe("12");
    expect(formatValue(null, "COUNT")).toBe("—");
  });
});
