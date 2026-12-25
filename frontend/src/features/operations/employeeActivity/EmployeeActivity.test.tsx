import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server, signedInAs } from "../../../test/server";
import { renderApp } from "../../../test/utils";
import type { ActivitySummary } from "./api";
import { initials, percent, targetNote } from "./progress";

const RM = { id: 1, code: "RM", name: "Relationship Management" };
const ASHA = { id: 21, full_name: "Asha RM", department: RM };
const RAVI = { id: 22, full_name: "Ravi RM", department: RM };
const none = { value: null, state: "NO_ACTIVE_PLAN" };
const summary: ActivitySummary = {
  calls: { total: 14, lead: 9, client: 5, target: { value: 20, state: "CONFIGURED" } },
  meetings: { completed: 1, recorded: 2, target: none },
  follow_ups: { due: 4, overdue: 1, due_today: 1, upcoming: 0, completed: 1, completed_inferred: 1, rescheduled: 0, cancelled: 0, overdue_now: 3, due_today_now: 1, upcoming_now: 6 },
  responsibilities: { completed: 2, expected: 3 },
  pipeline: { open: 8, converted: 1, closed: 0 },
  portfolio: { clients: 12, reviews: 2, reviews_completed: 1, by_status: { APPROVED: 1, SUBMITTED: 1 } },
};
const insights = {
  calls: { people: 11, with_follow_up: 6, by_outcome: [{ code: "NO_ANSWER", label: "No answer", count: 4 }] },
  meetings: { people: 1, held: 2, scheduled: 1, not_held: 0, cancelled: 0 },
  pipeline: { overdue: 2, no_follow_up: 1, by_stage: [{ label: "Assigned", count: 8 }] },
  portfolio: { overdue: 3, due: 1, in_progress: 0, submitted: 1 },
};
const daily = {
  date: "2026-12-23", calls: 14, lead_calls: 9, client_calls: 5, calls_target: { value: 20, state: "CONFIGURED" }, meetings: 1, meetings_target: none,
  follow_ups_due: 4, follow_ups_completed: 1, follow_ups_completed_inferred: 1, follow_ups_overdue: 1, responsibilities_completed: 2, responsibilities_expected: 3, reviews_completed: 1,
};
const client = { party: "CLIENT", party_id: 5, party_ref: "CFS-00005", party_name: "Meena Client" };
const lead = { party: "LEAD", party_id: 6, party_ref: "L-000006", party_name: "New Lead" };
const ROWS: Record<string, object[]> = {
  calls: [
    { source: "LEAD_CALL", id: 1, ...lead, employee_name: "Asha RM", at: "2026-12-23T04:30:00Z", logged_at: "2026-12-23T04:31:00Z", outcome: "No answer", outcome_code: "NO_ANSWER", notes: "Try after lunch", next_followup_at: "2026-12-24T05:30:00Z", followup_status: "UPCOMING", counted: true },
    { source: "RM_ACTIVITY", id: 1, ...client, employee_name: "Asha RM", at: "2026-12-23T05:30:00Z", logged_at: "2026-12-23T05:31:00Z", outcome: "Spoke", outcome_code: "", notes: "Wants a top-up", next_followup_at: null, followup_status: "", counted: false },
  ],
  meetings: [{ source: "RM_ACTIVITY", id: 2, ...client, at: "2026-12-23T06:30:00Z", kind: "Meeting - existing client", mode: "In person", status: "HELD", purpose: "Review", outcome: "Will confirm", cancel_reason: "", notes: "Discussed SIP", next_followup_at: null, followup_status: "", counted: true },
    { source: "APPOINTMENT", id: 4, ...lead, at: "2026-12-23T07:30:00Z", kind: "Booked meeting", mode: "Video", status: "HELD", purpose: "Introduction", outcome: "", cancel_reason: "", notes: "", next_followup_at: null, followup_status: "", counted: false },
    { source: "APPOINTMENT", id: 5, ...lead, at: "2026-12-23T08:30:00Z", kind: "Booked meeting", mode: "Video", status: "CANCELLED", purpose: "Introduction", outcome: "", cancel_reason: "Travelling", notes: "", next_followup_at: null, followup_status: "", counted: false }],
  "follow-ups": [{ source: "LEAD_CALL", id: 3, ...lead, set_at: "2026-12-20T04:30:00Z", due_at: "2026-12-22T04:30:00Z", status: "OVERDUE", completed_at: null, later_contact_at: null, reason: "", notes: "Call again" },
    { source: "LEAD_CALL", id: 4, ...lead, set_at: "2026-12-20T04:30:00Z", due_at: "2026-12-21T04:30:00Z", status: "COMPLETED_INFERRED", completed_at: null, later_contact_at: "2026-12-21T09:30:00Z", reason: "", notes: "Send form" },
    { source: "SOURCING_FOLLOWUP", id: 5, ...lead, set_at: "2026-12-20T04:30:00Z", due_at: "2026-12-21T04:30:00Z", status: "COMPLETED", completed_at: "2026-12-21T05:30:00Z", later_contact_at: null, reason: "", notes: "Papers sent" }],
  pipeline: [{ kind: "LEAD", id: 6, ref: "L-000006", name: "New Lead", stage: "Assigned", result: "OPEN", assigned_at: null, closed_on: null, last_outcome: "No answer", last_note: "Rang twice", last_contact_at: null, next_followup_at: null }],
  clients: [{ id: 5, client_code: "CFS-00005", name: "Meena Client", is_active: true, kyc_status: "Verified", last_approved_review_date: null, review_due_on: "2027-03-01", review_state: "not_due", open_review: null }],
  reviews: [{ id: 9, client_id: 5, client_code: "CFS-00005", client_name: "Meena Client", review_date: "2026-12-23", status: "APPROVED", status_label: "Approved", submitted_at: null, decided_at: null, completed: true }],
};

// the shared shell of every department; an RM keeps the tabs above
const tabView = (key: string, label: string, empty = `No ${label.toLowerCase()}`, note = "") => ({ key, label, empty, note, state_labels: {} });
const RM_STAFF = {
  role: "RM", role_label: "Relationship Manager", designation: "", duties: { expected: 3, completed: 2, pending: 1, overdue: 0, completed_late: 0 }, pending: { open: 9, overdue: 3 },
  kpis: [], daily: [], attention: [], data_notes: [],
  tabs: [{ key: "duties", label: "Duties", views: [tabView("scheduled", "Scheduled duties"), tabView("assigned", "Assigned tasks")] }, { key: "pending", label: "Pending", views: [tabView("items", "Pending items")] }],
};
const staffRow = (employee: object) => ({ employee, role: "RM", role_label: "Relationship Manager", first_login_at: "2026-12-23T04:00:00Z", duties: RM_STAFF.duties, headline: [{ label: "Calls", value: 14, target: 20, tone: "neutral" }], pending: RM_STAFF.pending });
const HARI = { id: 31, full_name: "Hari HR", department: { id: 2, code: "HR", name: "Human Resources" } };

let seen: URL[] = [];
beforeEach(() => { seen = []; });
const calls = (part: string) => seen.filter((u) => u.pathname.endsWith(part));
const last = (part: string) => Object.fromEntries(calls(part).at(-1)!.searchParams);

function handlers(role: "Admin" | "Operations Manager" = "Admin") {
  const range = (url: URL) => ({
    date_from: url.searchParams.get("date_from") ?? "2026-12-23", date_to: url.searchParams.get("date_to") ?? "2026-12-23",
    server_time: "2026-12-22T19:00:00Z", timezone: "Asia/Kolkata", // already 23 December in India
  });
  const note = (request: Request) => { const url = new URL(request.url); seen.push(url); return url; };
  const work = { total: 0, completed: 0, pending: 0, overdue: 0, completed_late: 0 };
  const monitor = { date: "2026-12-23", server_time: "2026-12-22T19:00:00Z", department: RM, employees: [{ employee: ASHA, daily_activity: work, assigned_tasks: work }] };
  return [
    signedInAs(role),
    http.get("*/api/v1/operations/daily-summary/", () => HttpResponse.json(monitor)),
    http.get("*/api/v1/operations/team/daily-summary/", () => HttpResponse.json(monitor)),
    http.get("*/api/v1/departments/", () => HttpResponse.json([])),
    http.get("*/api/v1/employees/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
    http.get("*/api/v1/operations/employee-activity/all/", ({ request }) =>
      HttpResponse.json({ ...range(note(request)), employees: [staffRow(ASHA), staffRow(RAVI), { ...staffRow(HARI), role: "HR", role_label: "HR", headline: [], first_login_at: null, pending: { open: 0, overdue: 0 } }] })),
    http.get("*/api/v1/operations/employee-activity/all/:id/", ({ request, params }) =>
      HttpResponse.json({ ...range(note(request)), employee: params.id === "22" ? RAVI : ASHA, ...RM_STAFF })),
    http.get("*/api/v1/operations/employee-activity/", ({ request }) =>
      HttpResponse.json({ ...range(note(request)), employees: [{ employee: ASHA, summary }, { employee: RAVI, summary }] })),
    http.get("*/api/v1/operations/employee-activity/:id/", ({ request, params }) =>
      HttpResponse.json({ ...range(note(request)), employee: params.id === "22" ? RAVI : ASHA, summary, insights, daily: [daily] })),
    http.get("*/api/v1/operations/employee-activity/all/:id/export/excel/", ({ request }) => {
      note(request);
      return new HttpResponse("xlsx", { headers: { "Content-Disposition": 'attachment; filename="employee-activity-21.xlsx"' } });
    }),
    http.get("*/api/v1/operations/employee-activity/:id/:tab/", ({ request, params }) => {
      note(request);
      const results = ROWS[String(params.tab)];
      return HttpResponse.json({ count: params.tab === "calls" ? 60 : results.length, next: null, previous: null, results });
    }),
  ];
}
const DETAIL = "/admin/operations/activity/21";
const openTab = async (name: string) => userEvent.click(await screen.findByRole("tab", { name }));

describe("target figures", () => {
  it("shows a dash for a missing target, never zero", () => {
    expect(percent(14, 20)).toBe(70);
    expect(percent(14, null)).toBeNull();
    expect(percent(0, 0)).toBeNull();
    expect([initials("Asha R Verma"), initials("Asha")]).toEqual(["AV", "A"]);
    expect(targetNote({ value: 20, state: "CONFIGURED" })).toBeUndefined();
    expect(targetNote(none)).toMatch(/no active kra plan/i);
    expect(targetNote({ value: null, state: "SOMETHING_NEW" })).toBe("No target is available");
  });
});

describe("Employee Activity in the CFS Monitor", () => {
  it("sits below the daily responsibilities table and opens the chosen employee", async () => {
    server.use(...handlers());
    renderApp("/admin/operations");
    // all departments first; the RMs' own table is one click away and unchanged
    await userEvent.click(await screen.findByRole("button", { name: "Relationship Managers 2" }));
    await screen.findByRole("group", { name: "Calls: 28 / 40" });
    const table = await screen.findByRole("table", { name: "Employee activity overview" });
    const above = screen.getByRole("table", { name: "Employee summary" });
    expect(above.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const row = (await within(table).findByRole("link", { name: "Asha RM" })).closest("tr")!;
    expect(row).toHaveTextContent("14 / 20");
    expect(row).toHaveTextContent("70%");
    expect(row).toHaveTextContent("1 / —");
    expect(row).toHaveTextContent("4 due · 1 completed1 contacted later (inferred)3 overdue now");
    expect(within(table).getByRole("columnheader", { name: "Pipeline (now)" })).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: "Clients (now)" })).toBeInTheDocument();
    // the team's figures add up the rows; the target too, because everyone has one
    expect(screen.getByRole("group", { name: "Calls: 28 / 40" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Meetings: 2 / —" })).toHaveTextContent("No target set");
    expect(screen.getByRole("group", { name: "Overdue: 6" })).toHaveTextContent("Follow-ups of 2 employees");
    expect(last("/employee-activity/")).toMatchObject({ date_from: "2026-12-23", date_to: "2026-12-23" });
    // information only: no Admin Review workflow
    expect(screen.queryByText(/admin review|reviewed/i)).not.toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: /review/i })).not.toBeInTheDocument();
    await userEvent.click(within(table).getByRole("link", { name: "Asha RM" }));
    expect(await screen.findByRole("heading", { name: "Asha RM" })).toBeInTheDocument();
  });

  it("is not shown to an Operations Manager, and nobody but the Admin can open the page", async () => {
    server.use(...handlers("Operations Manager"));
    const { unmount } = renderApp("/admin/operations");
    expect(await screen.findByRole("table", { name: "Employee summary" })).toBeInTheDocument();
    expect(screen.queryByText("Employee Activity")).not.toBeInTheDocument();
    unmount();
    renderApp(DETAIL);
    expect(await screen.findByRole("heading", { name: /don't have access/i })).toBeInTheDocument();
    expect(seen).toHaveLength(0);
  });
});

describe("Employee Activity detail", () => {
  it("shows the summary and the daily breakdown, and filters by the date shortcuts", async () => {
    server.use(...handlers());
    renderApp(DETAIL);
    expect(await screen.findByRole("group", { name: "Calls: 14 / 20" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Meetings: 1 / —" })).toHaveTextContent(/no active kra plan/i);
    expect(screen.getByRole("table", { name: "Daily activity" })).toHaveTextContent("23 Dec 2026");
    await userEvent.click(screen.getByRole("button", { name: "Yesterday" }));
    await waitFor(() => expect(last("/21/")).toEqual({ date_from: "2026-12-22", date_to: "2026-12-22" }));
    await userEvent.click(screen.getByRole("button", { name: "Last 7 days" }));
    await waitFor(() => expect(last("/21/")).toEqual({ date_from: "2026-12-17", date_to: "2026-12-23" }));
    expect(screen.getByRole("button", { name: "Last 7 days" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByText(/17 Dec 2026 to 23 Dec 2026/)).toBeInTheDocument();
  });

  it("keeps the dates when another employee is chosen", async () => {
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    await screen.findByRole("heading", { name: "Asha RM" });
    await userEvent.click(await screen.findByRole("combobox", { name: "Employee" }));
    await userEvent.click(await screen.findByRole("option", { name: "Ravi RM" }));
    expect(await screen.findByRole("heading", { name: "Ravi RM" })).toBeInTheDocument();
    expect(last("/22/")).toEqual({ date_from: "2026-12-01", date_to: "2026-12-05" });
  });

  it("lists lead and client calls with notes, by page and by party", async () => {
    server.use(...handlers());
    renderApp(DETAIL);
    await openTab("Calls");
    const table = await screen.findByRole("table", { name: "Calls" });
    expect(await within(table).findByText("Try after lunch")).toBeInTheDocument();
    expect(within(table).getByText("Wants a top-up")).toBeInTheDocument();
    expect(within(table).getByText("Upcoming")).toBeInTheDocument();
    expect(within(table).getByText(/not counted twice/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /next page/i }));
    await waitFor(() => expect(last("/calls/").page).toBe("2"));
    expect(screen.getByRole("group", { name: "People called: 11" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Chosen outcomes" })).toHaveTextContent("No answer: 4");
    await userEvent.click(screen.getByRole("button", { name: "Existing clients" }));
    await waitFor(() => expect(last("/calls/")).toMatchObject({ party: "CLIENT", page: "1" }));
  });

  it("shows meetings, follow-ups, pipeline and portfolio", async () => {
    server.use(...handlers());
    renderApp(DETAIL);
    await openTab("Meetings");
    expect(await screen.findByText("Discussed SIP")).toBeInTheDocument();
    expect(screen.getByText("Will confirm")).toBeInTheDocument();
    // a booked meeting stores no outcome: that is said, and a cancel reason is not shown as one
    expect(screen.getAllByText("Not recorded")).toHaveLength(1);
    expect(screen.getByText("Cancel reason: Travelling")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /next action|duration/i })).not.toBeInTheDocument();
    await openTab("Follow-ups");
    expect(await within(await screen.findByRole("table", { name: "Follow-ups" })).findByText("Overdue")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Overdue: 3" })).toHaveTextContent("Now");
    // inferred is never shown or counted as completed
    expect(screen.getByRole("group", { name: "Completed: 1" })).not.toHaveTextContent("Now");
    expect(screen.getByRole("group", { name: "Contacted later (inferred): 1" })).toHaveTextContent("Not recorded as done");
    const inferred = screen.getByText("Send form").closest("tr")!;
    expect(inferred).toHaveTextContent("Contacted later (inferred)");
    expect(inferred).toHaveTextContent("Not recordedLater contact");
    expect(within(inferred).queryByText("Completed")).not.toBeInTheDocument();
    expect(within(screen.getByText("Papers sent").closest("tr")!).getByText("Completed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "All open now" }));
    await waitFor(() => expect(last("/follow-ups/").scope).toBe("OPEN_NOW"));
    await openTab("Pipeline");
    expect(await screen.findByText("Rang twice")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Follow-up overdue: 2" })).toHaveTextContent("Now");
    expect(screen.getByRole("group", { name: "Converted: 1" })).toHaveTextContent("In these dates");
    expect(screen.getByText(/current position, not that of the chosen dates/i)).toBeInTheDocument();
    await openTab("Portfolio");
    expect(await screen.findByText("Approved")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Reviews overdue: 3" })).toHaveTextContent("Now");
    expect(screen.getByRole("heading", { name: "Assigned clients (now)" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Meena Client" })).toHaveAttribute("href", "/clients/5");
  });

  it("exports with the filters on screen, and shows a refusal", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    await openTab("Follow-ups");
    await userEvent.click(screen.getByRole("button", { name: "Export Excel" }));
    await waitFor(() => expect(last("/export/excel/")).toEqual({ date_from: "2026-12-01", date_to: "2026-12-05", scope: "DUE_IN_RANGE" }));
    server.use(http.get("*/api/v1/operations/employee-activity/all/:id/export/excel/", () => HttpResponse.json({ code: "summary_unavailable", message: "This summary is not available." }, { status: 403 })));
    await userEvent.click(await screen.findByRole("button", { name: "Export Excel" }));
    expect(await screen.findByText("This summary is not available.")).toBeInTheDocument();
  });

  it("keeps the dates between tabs, and offers a retry or a calm empty state", async () => {
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    let fail = true;
    server.use(http.get("*/api/v1/operations/employee-activity/21/:tab/", ({ request }) => {
      seen.push(new URL(request.url));
      return fail ? HttpResponse.json({ code: "error", message: "The server is busy." }, { status: 500 }) : HttpResponse.json({ count: 0, next: null, previous: null, results: [] });
    }));
    await openTab("Calls");
    expect(await screen.findByText("The server is busy.")).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No calls in these dates")).toBeInTheDocument();
    await openTab("Meetings");
    expect(await screen.findByText("No meetings in these dates")).toBeInTheDocument();
    expect(last("/meetings/")).toMatchObject({ date_from: "2026-12-01", date_to: "2026-12-05" });
  });

  it("explains an employee that cannot be opened, without a pointless retry", async () => {
    server.use(...handlers());
    server.use(http.get("*/api/v1/operations/employee-activity/all/21/", () => HttpResponse.json({ code: "not_found", message: "Not found." }, { status: 404 })));
    renderApp(DETAIL);
    expect(await screen.findByRole("alert")).toHaveTextContent("Not found.");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to CFS Monitor" })).toHaveAttribute("href", "/admin/operations");
  });

  it("shows the same records as labelled cards on a phone", async () => {
    vi.spyOn(window, "matchMedia").mockImplementation((query: string) => ({ matches: /max-width:599/.test(query), media: query, onchange: null, addListener: () => undefined, removeListener: () => undefined, addEventListener: () => undefined, removeEventListener: () => undefined, dispatchEvent: () => false }) as MediaQueryList);
    server.use(...handlers());
    renderApp(DETAIL);
    await openTab("Calls");
    const list = await screen.findByRole("region", { name: "Calls" });
    expect(await within(list).findByText("Try after lunch")).toBeInTheDocument();
    expect(within(list).getAllByText("Discussion notes")).toHaveLength(2);
    expect(screen.queryByRole("table", { name: "Calls" })).not.toBeInTheDocument();
    vi.restoreAllMocks();
  });
});
