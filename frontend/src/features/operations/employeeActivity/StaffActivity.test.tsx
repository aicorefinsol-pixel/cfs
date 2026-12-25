/** The shared all-department page: an HR and an Insurance employee stand in for every role, because
 * the backend describes each table. The mock API lives in this test only. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server, signedInAs } from "../../../test/server";
import { renderApp } from "../../../test/utils";
import type { StaffDetail, StaffKra, StaffRecords } from "./api";

const HEMA = { id: 31, full_name: "Hema HR", department: { id: 2, code: "HR", name: "Human Resources" } };
const ISHA = { id: 41, full_name: "Isha Insurance", department: { id: 3, code: "INS", name: "Insurance" } };
const duties = { expected: 4, completed: 3, pending: 1, overdue: 1, completed_late: 1 };
const view = (key: string, label: string, empty: string, note = "", state_labels = {}) => ({ key, label, empty, note, state_labels });
const pendingRow = { id: "hiring-1", state: "OVERDUE" as const, cells: { title: "Senior RM", kind: "Hiring requirement", reference: "HR-REQ-00001", due_at: "2026-12-20", since: null, detail: null, status: "Overdue" } };

const detail: Omit<StaffDetail, "date_from" | "date_to" | "server_time" | "timezone"> = {
  employee: HEMA, role: "HR", role_label: "Human Resources", designation: "HR Executive", duties, pending: { open: 8, overdue: 1 },
  kpis: [
    { key: "stages", label: "Hiring stages done", value: 2, now: false, tone: "neutral", tab: "hiring", view: "requirements" },
    { key: "iaps", label: "IAPs held", value: 1, now: false, tone: "neutral", tab: "iaps", view: "events" },
    { key: "late", label: "Requirements overdue", value: 1, now: true, tone: "error", tab: "hiring", view: "requirements" },
  ],
  tabs: [
    { key: "duties", label: "Duties", views: [view("scheduled", "Scheduled duties", "No duties were scheduled in these dates"), view("assigned", "Assigned tasks", "No assigned tasks in these dates")] },
    { key: "hiring", label: "Hiring", views: [view("requirements", "Hiring requirements", "No hiring work in these dates", "Requirements open now.")] },
    { key: "attendance", label: "Login & Attendance", views: [view("days", "Login record", "No days to show yet", "A login is not attendance.", { DONE: "Logged in", OPEN: "No login recorded" })] },
    { key: "pending", label: "Pending", views: [view("items", "Pending items", "Nothing is pending")] },
  ],
  daily: [{ date: "2026-12-23", first_login_at: "2026-12-23T04:05:00Z", duties_completed: 3, duties_expected: 4, actions: { stages: 2, iaps: 1 } }],
  attention: [pendingRow], data_notes: ["Only the first login of a day is stored. Logout time and hours are not."],
};
const hiring: StaffRecords = {
  count: 30, next: null, previous: null, states: { OPEN: 29, OVERDUE: 1 },
  columns: [
    { key: "title", label: "Position", type: "text" }, { key: "reference", label: "Reference", type: "text" }, { key: "status", label: "Status", type: "status" },
    { key: "premium", label: "Budget", type: "money" }, { key: "due_at", label: "Due", type: "datetime" }, { key: "logout", label: "Logout", type: "text" }, { key: "files", label: "Evidence", type: "files" },
  ],
  results: [
    { id: "1", state: "OVERDUE", cells: { title: "Senior RM", reference: "HR-REQ-00001", status: "Overdue", premium: 250000, due_at: "2026-12-20", logout: "Not recorded", files: [{ name: "jd.pdf", url: "/api/v1/hr-hiring/evidence/7/download/", by: "Hema HR" }, { name: "old.pdf", url: "/api/v1/hr-hiring/evidence/8/download/", by: "Not recorded" }] } },
    { id: "2", state: "OPEN", cells: { title: "Analyst", reference: "HR-REQ-00002", status: "On hold", premium: null, due_at: "2026-12-24T07:30:00Z", logout: null, files: [] } },
  ],
};
const line = { weight: 2, unit: "", lower_is_better: false, basis: "Monthly", measured_by: "System records", target_to_date: 3, override_from: null, override_to: null, official_points: null, reason: "" };
const kra: StaffKra = {
  month: "2026-12-01", cutoff: "2026-12-22T19:00:00Z", cutoff_date: "2026-12-23", plan: "HR KRA v1", plan_reason: "", provisional: true, official: null,
  lines: [
    { ...line, code: "HR_H05", name: "IAPs led by HR", target: 4, target_source: "OVERRIDE", override_from: "2026-12-01", override_to: "2026-12-31", actual: 3, achievement_pct: 100 },
    { ...line, code: "HR_H09", name: "Policy upkeep", target: null, target_to_date: null, target_source: null, actual: null, achievement_pct: null, measured_by: "Scored by HR", reason: "HR scores this after the month is calculated." },
  ],
};

const LOGINS: StaffRecords = {
  count: 2, next: null, previous: null, states: { DONE: 1, OPEN: 1 },
  columns: [{ key: "title", label: "Day", type: "text" }, { key: "status", label: "Status", type: "status" }, { key: "logout", label: "Logout", type: "text" }, { key: "hours", label: "Hours worked", type: "text" }],
  results: [
    { id: "a", state: "DONE", cells: { title: "Wednesday", status: "Logged in", logout: "Not recorded", hours: "Not recorded" } },
    { id: "b", state: "OPEN", cells: { title: "Tuesday", status: "No login recorded", logout: "Not recorded", hours: "Not recorded" } },
  ],
};

let seen: URL[] = [];
beforeEach(() => { seen = []; });
const last = (part: string) => Object.fromEntries(seen.filter((u) => u.pathname.endsWith(part)).at(-1)!.searchParams);
const API = "*/api/v1/operations/employee-activity/all/";

function handlers() {
  const range = (request: Request) => {
    const url = new URL(request.url);
    seen.push(url);
    return { date_from: url.searchParams.get("date_from") ?? "2026-12-23", date_to: url.searchParams.get("date_to") ?? "2026-12-23", server_time: "2026-12-22T19:00:00Z", timezone: "Asia/Kolkata" };
  };
  const row = (employee: object, role: string, extra: object) => ({ employee, role, role_label: role, first_login_at: null, duties, headline: [], pending: { open: 0, overdue: 0 }, ...extra });
  return [
    signedInAs("Admin"),
    http.get("*/api/v1/operations/daily-summary/", () => HttpResponse.json({ date: "2026-12-23", server_time: "2026-12-22T19:00:00Z", department: null, employees: [] })),
    http.get("*/api/v1/departments/", () => HttpResponse.json([])),
    http.get("*/api/v1/employees/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
    http.get(API, ({ request }) => HttpResponse.json({ ...range(request), employees: [
      row(ISHA, "INSURANCE", {}),
      row(HEMA, "HR", { first_login_at: "2026-12-23T04:05:00Z", pending: { open: 8, overdue: 1 }, headline: [{ label: "Hiring stages done", value: 2, target: null, tone: "neutral" }] }),
    ] })),
    http.get(`${API}:id/`, ({ request, params }) => HttpResponse.json({ ...range(request), ...detail, ...(params.id === "41" ? { employee: ISHA, role: "INSURANCE", kpis: [], attention: [], tabs: [detail.tabs[0], detail.tabs[3]] } : {}) })),
    http.get(`${API}:id/kra/`, ({ request }) => { range(request); return HttpResponse.json(kra); }),
    http.get(`${API}:id/records/:tab/:view/`, ({ request, params }) => {
      range(request);
      if (params.tab === "attendance") return HttpResponse.json(LOGINS);
      return HttpResponse.json(params.tab === "hiring" ? hiring : { ...hiring, count: 0, states: {}, results: [] });
    }),
    http.get(`${API}:id/export/excel/`, ({ request }) => { range(request); return new HttpResponse("xlsx"); }),
  ];
}
const DETAIL = "/admin/operations/activity/31";
const openTab = async (name: string) => userEvent.click(await screen.findByRole("tab", { name }));

describe("every department in the CFS Monitor", () => {
  it("lists all employees, filters by department and opens one", async () => {
    server.use(...handlers());
    renderApp("/admin/operations");
    const table = await screen.findByRole("table", { name: "Employee activity overview" });
    const hema = (await within(table).findByRole("link", { name: "Hema HR" })).closest("tr")!;
    expect(hema).toHaveTextContent("09:35");
    expect(hema).toHaveTextContent("3 / 4");
    expect(hema).toHaveTextContent("Hiring stages done");
    expect(hema).toHaveTextContent("1 overdue");
    expect(screen.getByRole("group", { name: "Duties completed: 6 / 8" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Employees signed in: 1" })).toHaveTextContent("Of 2 active");
    await userEvent.click(screen.getByRole("button", { name: "HR 1" }));
    expect(screen.queryByRole("link", { name: "Isha Insurance" })).not.toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Duties completed: 3 / 4" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Hema HR" }));
    expect(await screen.findByRole("heading", { name: "Hema HR" })).toBeInTheDocument();
  });
});

describe("one employee of any department", () => {
  it("shows the role's tabs, the figures, what needs attention and the KRA", async () => {
    server.use(...handlers());
    renderApp(DETAIL);
    expect(await screen.findByRole("group", { name: "Duties completed: 3 / 4" })).toHaveTextContent("1 completed late");
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Summary", "Duties", "Hiring", "Login & Attendance", "Pending", "KRA"]);
    expect(screen.getByRole("group", { name: "Requirements overdue: 1" })).toHaveTextContent("Now");
    expect(screen.getByRole("group", { name: "IAPs held: 1" })).not.toHaveTextContent("Now");
    const attention = screen.getByRole("region", { name: "Needs attention" });
    expect(attention).toHaveTextContent("Senior RMHiring requirement · HR-REQ-00001 · Due 20 Dec 2026Overdue");
    expect(await screen.findByText("3 of 3")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Daily activity" })).toHaveTextContent("09:35");
    expect(screen.getByText(/logout time and hours are not/i)).toBeInTheDocument();
    expect(screen.queryByText(/admin review|reviewed/i)).not.toBeInTheDocument();
    // the RM endpoints are not asked about anyone else
    expect(seen.every((u) => u.pathname.includes("/employee-activity/all/"))).toBe(true);
    await userEvent.click(within(attention).getByRole("button", { name: "View all 8" }));
    expect(screen.getByRole("tab", { name: "Pending" })).toHaveAttribute("aria-selected", "true");
  });

  it("draws the backend's columns, links files to the checked download, and filters on the server", async () => {
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    await openTab("Hiring");
    const table = await screen.findByRole("table", { name: "Hiring requirements" });
    const first = (await within(table).findByText("Senior RM")).closest("tr")!;
    expect(first).toHaveTextContent("HR-REQ-00001");
    expect(first).toHaveTextContent("₹2,50,000");
    expect(first).toHaveTextContent("20 Dec 2026");
    expect(first).toHaveTextContent("Not recorded");
    expect(within(first).getByRole("link", { name: "jd.pdf" })).toHaveAttribute("href", "/api/v1/hr-hiring/evidence/7/download/");
    expect(first).toHaveTextContent("jd.pdfUploaded by: Hema HR");
    expect(first).toHaveTextContent("old.pdfUploaded by: Not recorded");
    // nothing stored is a dash, never a zero
    expect(within(table).getByText("Analyst").closest("tr")).toHaveTextContent("—");
    expect(within(table).queryByRole("columnheader", { name: "Reference" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /next page/i }));
    await waitFor(() => expect(last("/hiring/requirements/")).toEqual({ date_from: "2026-12-01", date_to: "2026-12-05", page: "2" }));
    await userEvent.click(screen.getByRole("button", { name: "Overdue 1" }));
    await waitFor(() => expect(last("/hiring/requirements/")).toEqual({ date_from: "2026-12-01", date_to: "2026-12-05", state: "OVERDUE", page: "1" }));
  });

  it("switches between the lists of a tab, with a calm empty state and a retry", async () => {
    server.use(...handlers());
    renderApp(DETAIL);
    await openTab("Duties");
    expect(await screen.findByText("No duties were scheduled in these dates")).toBeInTheDocument();
    server.use(http.get(`${API}:id/records/duties/assigned/`, () => HttpResponse.json({ code: "error", message: "The server is busy." }, { status: 500 }), { once: true }));
    await userEvent.click(screen.getByRole("button", { name: "Assigned tasks" }));
    expect(await screen.findByText("The server is busy.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No assigned tasks in these dates")).toBeInTheDocument();
  });

  it("shows the KRA with its override, and a reason where nothing is measured", async () => {
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    await openTab("KRA");
    const table = await screen.findByRole("table", { name: "KRA" });
    const iap = (await within(table).findByText("IAPs led by HR")).closest("tr")!;
    expect(iap).toHaveTextContent("Approved overrideFrom 01 Dec 2026 to 31 Dec 2026");
    expect(within(iap).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    expect(within(table).getByText("Policy upkeep").closest("tr")).toHaveTextContent("HR scores this after the month is calculated.");
    expect(screen.getByText("Month in progress")).toBeInTheDocument();
    // the actuals run past the chosen To date, and the screen says so
    expect(screen.getByText(/^Actuals calculated through/)).toHaveTextContent("Actuals calculated through 23 Dec 2026, not only to the selected To date (05 Dec 2026).");
    server.use(http.get(`${API}:id/kra/`, () => HttpResponse.json({ ...kra, plan: null, lines: [], plan_reason: "No KRA plan applies to this employee for this month." })));
    await userEvent.click(screen.getByRole("button", { name: "Yesterday" }));
    expect(await screen.findByText("No KRA plan applies to this employee for this month.")).toBeInTheDocument();
  });

  it("says which day HR's official score covers", async () => {
    server.use(...handlers());
    server.use(http.get(`${API}:id/kra/`, () => HttpResponse.json({ ...kra, provisional: false, cutoff_date: "2026-12-31", official: { status: "Finalized", final_total: 7.5, maximum: 10, band: "Good", cutoff_date: "2026-12-31" } })));
    renderApp(`${DETAIL}?from=2026-12-31&to=2026-12-31`);
    await openTab("KRA");
    expect(await screen.findByText(/^Official: Finalized/)).toHaveTextContent("7.5 of 10 (Good)");
    expect(screen.getByText(/^Actuals calculated through/)).toHaveTextContent("Actuals calculated through 31 Dec 2026. The official score covers through 31 Dec 2026.");
  });

  it("names who reported the work under the report, whoever holds the task", async () => {
    const reported: StaffRecords = {
      count: 1, next: null, previous: null, states: { OPEN: 1 },
      columns: [{ key: "title", label: "Task", type: "text" }, { key: "status", label: "Status", type: "status" }, { key: "report", label: "Work reported", type: "long" }, { key: "reported_by", label: "Reported by", type: "text" }],
      results: [{ id: "9", state: "OPEN", cells: { title: "Edit reel", status: "In progress", report: "First cut", reported_by: "Disha (work report)" } }],
    };
    server.use(...handlers());
    server.use(http.get(`${API}:id/records/duties/assigned/`, () => HttpResponse.json(reported)));
    renderApp(DETAIL);
    await openTab("Duties");
    await userEvent.click(await screen.findByRole("button", { name: "Assigned tasks" }));
    expect((await screen.findByText("First cut")).closest("td")).toHaveTextContent("First cutReported by: Disha (work report)");
    expect(screen.queryByRole("columnheader", { name: "Reported by" })).not.toBeInTheDocument();
  });

  it("never calls a login done, complete or attended", async () => {
    server.use(...handlers());
    renderApp(DETAIL);
    await openTab("Login & Attendance");
    expect(await screen.findByRole("button", { name: "Logged in 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "No login recorded 1" })).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Login record" });
    expect((await within(table).findByText("Wednesday")).closest("tr")).toHaveTextContent("WednesdayLogged inNot recordedNot recorded");
    expect(screen.queryByText(/^(done|completed|present|attended)\b/i)).not.toBeInTheDocument();
  });

  it("goes back to the summary when the next employee has no such tab, keeping the dates", async () => {
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    await openTab("Hiring");
    await userEvent.click(screen.getByRole("combobox", { name: "Employee" }));
    await userEvent.click(await screen.findByRole("option", { name: "Isha Insurance" }));
    expect(await screen.findByRole("heading", { name: "Isha Insurance" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("tab", { name: "Summary" })).toHaveAttribute("aria-selected", "true"));
    expect(screen.queryByRole("tab", { name: "Hiring" })).not.toBeInTheDocument();
    expect(last("/41/")).toEqual({ date_from: "2026-12-01", date_to: "2026-12-05" });
  });

  it("exports the employee and dates on screen", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    server.use(...handlers());
    renderApp(`${DETAIL}?from=2026-12-01&to=2026-12-05`);
    await screen.findByRole("group", { name: "Duties completed: 3 / 4" });
    await userEvent.click(screen.getByRole("button", { name: "Export Excel" }));
    await waitFor(() => expect(last("/31/export/excel/")).toEqual({ date_from: "2026-12-01", date_to: "2026-12-05" }));
    vi.restoreAllMocks();
  });
});
