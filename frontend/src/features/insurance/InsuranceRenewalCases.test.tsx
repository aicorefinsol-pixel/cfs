import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import { COMPANY, baseHandlers, capture, err, page, policyWith, type Captured } from "./clientPolicy.fixtures";
import type { RenewalCaseDetail, RenewalDashboard, RenewalKpiRow, RenewalKpis } from "./renewalApi";

const DASHBOARD: RenewalDashboard = {
  as_of: "2026-11-10", scope: "mine", month: "2026-11", is_manager: false,
  cards: { upcoming_renewals: 6, my_renewals: 4, follow_ups_due_today: 2, follow_ups_missed: 1, overdue_renewals: 1,
    renewed_this_month: 3, declined_lost_this_month: 2, open_cases: 9, unassigned_cases: 0 },
  pipeline: { overdue: 1, days_0_30: 8, days_31_60: 6, days_61_90: 5 },
  definitions: {},
};

const ROW: RenewalKpiRow = {
  eligible: 5, renewed: 2, declined: 1, lost: 1, open: 1, overdue: 1, renewed_on_time: 1, follow_ups_due: 4,
  follow_ups_completed: 3, follow_ups_missed: 1, premium_due: "150000.00", premium_renewed: "30000.00",
  premium_renewed_new_terms: "54000.00", conversion_rate: 40, on_time_rate: 50, follow_up_completion_rate: 75,
  premium_retention_rate: 20,
};

const KPIS: RenewalKpis = {
  cohort: "2026-11", as_of: "2026-11-10", status: "provisional", provisional_reasons: ["1 eligible case(s) still open."],
  is_manager: true, excluded: 2, terms_without_case: 0, premium_frequency_mixed: false, total: ROW,
  employees: [
    { ...ROW, employee_id: 5, employee_name: "Neha INS" },
    { ...ROW, eligible: 0, renewed: 0, conversion_rate: null, employee_id: null, employee_name: null },
  ],
};

const CASE: RenewalCaseDetail = {
  id: 70,
  policy: { id: 40, client_id: 9, client_name: "Kavita Sharma", company_id: COMPANY.id, company_name: "Star Health",
    insurance_type_id: 12, insurance_type_display: "Health", status: "ACTIVE",
    responsible_employee: { id: 5, full_name: "Neha INS", is_active: true } },
  term: { id: 101, sequence: 1, policy_number: "SH/2026/0001", premium_amount: "24000.00", premium_frequency: "ANNUAL",
    start_date: "2025-12-01", expiry_date: "2026-11-30" },
  due_date: "2026-11-30", status: "PENDING", status_label: "Pending", is_open: true, is_overdue: false, overdue_at: null,
  days_to_expiry: 20, assigned_to: { id: 5, full_name: "Neha INS", is_active: true }, client_response: "",
  last_contact_at: null, quotation_amount: null, next_follow_up_on: null, remarks: "", closed_at: null,
  closed_by_name: null, close_reason: "", outcome_owner: null, renewed_on: null, renewal_term: null, task_id: 900,
  task_status: "PENDING", can_update: true, version: 2, created_at: "2026-10-31T00:00:00Z", updated_at: "2026-10-31T00:00:00Z",
  follow_ups: [],
  events: [{ id: 1, event_type: "CREATED", changes: { source: "scheduler" }, actor_name: "Scheduler", created_at: "2026-10-31T00:00:00Z" }],
};

function dashboardHandlers(dashboard: RenewalDashboard = DASHBOARD, seen: Captured[] = []) {
  return [
    ...baseHandlers(),
    http.get("*/api/v1/insurance/renewals/dashboard/", async (info) => { await capture(seen)(info); return HttpResponse.json(dashboard); }),
    http.get("*/api/v1/insurance/renewal-cases/", async (info) => { await capture(seen)(info); return HttpResponse.json(page([CASE])); }),
    http.get("*/api/v1/insurance/renewals/kpis/", async (info) => { await capture(seen)(info); return HttpResponse.json(KPIS); }),
    http.get("*/api/v1/insurance/renewals/assignees/", () => HttpResponse.json([{ id: 5, full_name: "Neha INS", department: "Insurance" }, { id: 6, full_name: "Omar", department: "Insurance" }])),
  ];
}

function caseHandlers(detail: RenewalCaseDetail, manager = false) {
  return [
    ...baseHandlers(),
    http.get("*/api/v1/insurance/access/", () => HttpResponse.json({ granted: true, renewal_manager: manager })),
    http.get("*/api/v1/insurance/renewal-cases/70/", () => HttpResponse.json(detail)),
    http.get("*/api/v1/insurance/renewals/assignees/", () => HttpResponse.json([{ id: 5, full_name: "Neha INS", department: "Insurance" }, { id: 6, full_name: "Omar", department: "Insurance" }])),
  ];
}

describe("Renewal cases dashboard", () => {
  it("shows the server's cards and pipeline, defaults to My renewals and lists the cases", async () => {
    const seen: Captured[] = [];
    server.use(...dashboardHandlers(DASHBOARD, seen));
    renderApp("/insurance/renewals");
    const cards = await screen.findByRole("region", { name: "Renewal workload" });
    for (const label of ["Upcoming renewals: 6", "My renewals: 4", "Follow-ups due today: 2", "Overdue renewals: 1",
      "Renewed this month: 3", "Declined / lost this month: 2"]) {
      expect(await within(cards).findByRole("group", { name: label })).toBeInTheDocument();
    }
    const pipeline = screen.getByRole("region", { name: "Renewal pipeline" });
    for (const label of ["Overdue: 1", "0–30 days: 8", "31–60 days: 6", "61–90 days: 5"]) {
      expect(within(pipeline).getByRole("group", { name: label })).toBeInTheDocument();
    }
    const table = await screen.findByRole("table", { name: "Renewal cases" });
    const row = (await within(table).findAllByRole("row"))[1];
    for (const text of ["Kavita Sharma", "SH/2026/0001", "Star Health", "Health", "30 Nov 2026 · in 20 days", "Pending", "Neha INS"]) {
      expect(row).toHaveTextContent(text);
    }
    const list = seen.find((s) => s.url.pathname.endsWith("/renewal-cases/"))!;
    expect(list.url.searchParams.get("scope")).toBe("mine");
    expect(list.url.searchParams.get("status")).toBe("open");
    expect(screen.queryByRole("combobox", { name: /^Employee/ })).toBeNull(); // managers only
    await userEvent.click(screen.getByRole("button", { name: "All renewals" }));
    await waitFor(() => expect(seen.filter((s) => s.url.pathname.endsWith("/dashboard/")).at(-1)?.url.searchParams.get("scope")).toBe("all"));
  });

  it("lets a manager filter by employee and shows the employee report with provisional status", async () => {
    const seen: Captured[] = [];
    server.use(...dashboardHandlers({ ...DASHBOARD, is_manager: true, cards: { ...DASHBOARD.cards, unassigned_cases: 2 } }, seen));
    renderApp("/insurance/renewals");
    expect(await screen.findByText(/2 open case\(s\) have no eligible responsible employee/)).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("combobox", { name: /^Employee/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Unassigned" }));
    await waitFor(() => expect(seen.filter((s) => s.url.pathname.endsWith("/renewal-cases/")).at(-1)?.url.searchParams.get("employee")).toBe("none"));
    await userEvent.click(screen.getByRole("tab", { name: "Employee report" }));
    const report = await screen.findByRole("table", { name: "Employee renewal report" });
    const rows = within(report).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Neha INS");
    expect(rows[1]).toHaveTextContent("40.0%");
    expect(rows[2]).toHaveTextContent("Unassigned");
    expect(rows[2]).toHaveTextContent("—"); // undefined rate, never 0 %
    expect(screen.getByText("Provisional")).toBeInTheDocument();
    expect(screen.getByText(/1 eligible case\(s\) still open/)).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Eligible: 5" })).toBeInTheDocument();
  });

  it("shows server errors and the empty state", async () => {
    server.use(...baseHandlers(),
      http.get("*/api/v1/insurance/renewals/dashboard/", () => err(500, "server_error", "Renewal figures are unavailable.")),
      http.get("*/api/v1/insurance/renewal-cases/", () => HttpResponse.json(page([]))));
    renderApp("/insurance/renewals");
    expect(await screen.findByText("Renewal figures are unavailable.")).toBeInTheDocument();
    expect(await screen.findByText("No renewal cases assigned to you match these filters.")).toBeInTheDocument();
  });
});

describe("Renewal case page", () => {
  it("records a contact with the client's response", async () => {
    const seen: Captured[] = [];
    server.use(...caseHandlers(CASE), http.post("*/api/v1/insurance/renewal-cases/70/contact/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ ...CASE, status: "CONTACTED", client_response: "INTERESTED", version: 3 });
    }));
    renderApp("/insurance/renewals/cases/70");
    await userEvent.click(await screen.findByRole("button", { name: "Record contact" }));
    const dialog = await screen.findByRole("dialog", { name: "Record client contact" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Save contact" }));
    expect(await within(dialog).findByText("Choose the client's response.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Client response/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Interested" }));
    await userEvent.type(within(dialog).getByLabelText("Note"), "Wants a quote");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save contact" }));
    expect(await screen.findByText("Contact recorded.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, client_response: "INTERESTED", note: "Wants a quote", status: null });
  });

  it("requires a reason for an outcome and offers Not applicable only to a manager", async () => {
    const seen: Captured[] = [];
    server.use(...caseHandlers(CASE), http.post("*/api/v1/insurance/renewal-cases/70/close/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ ...CASE, status: "LOST", is_open: false, version: 3 });
    }));
    renderApp("/insurance/renewals/cases/70");
    await userEvent.click(await screen.findByRole("button", { name: "Record outcome" }));
    const dialog = await screen.findByRole("dialog", { name: "Record the outcome" });
    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Outcome/ }));
    expect(screen.queryByRole("option", { name: /Not applicable/ })).toBeNull();
    await userEvent.click(await screen.findByRole("option", { name: /^Lost/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Record outcome" }));
    expect(await within(dialog).findByText("Enter the reason.")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/^Reason/), "Renewed with an agent");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record outcome" }));
    expect(await screen.findByText("Marked lost.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, outcome: "LOST", reason: "Renewed with an agent" });
  });

  it("shows a read-only case to other staff and the reassign action to a manager", async () => {
    server.use(...caseHandlers({ ...CASE, can_update: false }));
    const { unmount } = renderApp("/insurance/renewals/cases/70");
    expect(await screen.findByText("Only Neha INS or an Insurance Manager can update this case.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Record contact" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reassign" })).toBeNull();
    unmount();
    const seen: Captured[] = [];
    server.use(...caseHandlers(CASE, true), http.post("*/api/v1/insurance/renewal-cases/70/reassign/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ ...CASE, assigned_to: { id: 6, full_name: "Omar", is_active: true }, version: 3 });
    }));
    renderApp("/insurance/renewals/cases/70");
    await userEvent.click(await screen.findByRole("button", { name: "Reassign" }));
    const dialog = await screen.findByRole("dialog", { name: "Reassign renewal case" });
    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Employee/ }));
    expect(screen.queryByRole("option", { name: /Neha INS/ })).toBeNull(); // the current assignee
    await userEvent.click(await screen.findByRole("option", { name: /Omar/ }));
    await userEvent.type(within(dialog).getByLabelText(/^Reason/), "Neha on leave");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reassign" }));
    expect(await screen.findByText("Assigned to Omar.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, employee: 6, reason: "Neha on leave" });
  });
});

describe("Policy renewal completion date", () => {
  it("sends the renewal completion date and links the renewal case", async () => {
    const seen: Captured[] = [];
    const policy = policyWith({ renewal_case_id: 70 }, { start_date: "2025-12-01", expiry_date: "2026-11-30" });
    server.use(...baseHandlers(),
      http.get("*/api/v1/insurance/policies/40/", () => HttpResponse.json(policy)),
      http.get("*/api/v1/insurance/policies/40/history/", () => HttpResponse.json([])),
      http.post("*/api/v1/insurance/policies/40/renew/", async (info) => { await capture(seen)(info); return HttpResponse.json(policy); }));
    renderApp("/insurance/policies/40");
    expect(await screen.findByRole("link", { name: "Open renewal case #70" })).toHaveAttribute("href", "/insurance/renewals/cases/70");
    await userEvent.click(screen.getByRole("button", { name: "Renew" }));
    const dialog = await screen.findByRole("dialog", { name: /^Renew policy/ });
    await userEvent.type(within(dialog).getByLabelText(/^Annual total premium/), "26,500");
    fireEvent.change(within(dialog).getByLabelText("Renewal completed on"), { target: { value: "2026-11-08" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Renew policy" }));
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0].body?.renewed_on).toBe("2026-11-08");
  });
});
