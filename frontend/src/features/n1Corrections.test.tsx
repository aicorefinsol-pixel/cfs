/** N1 (27 Oct 2026): approved frontend corrections. Display and gating only - every rule stays on
 * the server. Covers: "Not verified" labels (transactions, client KYC), IST payment date, the KPI
 * actuals entry list, the Admin duplicate-mobile approval (D-18), the RM month summary
 * (formatting, live-data label, no employee record) and the Command Center review links. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type {
  ClientRow, EligibleActualComponents, EligibleActualEmployee, IncentiveStatement, KpiActualEntryRow, LeadDetail, RmSummary,
  TransactionRow,
} from "../api/types";
import { makeMe, server, signedInAs, signedInAsRoles } from "../test/server";

// P1 (27 Oct 2026, accounts 0016): MIS verifies only through its department - an MIS Executive
// filed under Operations (department capabilities from /auth/me).
const misInOperations = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("MIS Executive", {
  department_capabilities: ["department.verify_transactions", "department.verify_kyc"],
  transaction_verify_buckets: ["LUMPSUM", "NONE", "SIP"] })));
import { renderApp } from "../test/utils";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });

afterEach(() => { vi.useRealTimers(); });

describe("Not verified states (owner decision 27 Oct 2026)", () => {
  const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
    product_category: "SIP", product_category_name: "SIP", kpi_bucket: "SIP", transaction_date: "2026-10-18", amount: "5000.00",
    frequency: "MONTHLY", annualized_amount: "60000.00", external_ref: "SIP-1", description: "", status: "SUBMITTED",
    submitted_at: "2026-10-18T10:00:00Z", verified_at: null, evidence_ref: "", decision_note: "", commission_estimate: null,
    commission_credited: null, counts_for_kpi: false, version: 1 };

  it("shows a submitted transaction as Not verified, while the filter still sends SUBMITTED", async () => {
    const statuses: (string | null)[] = [];
    server.use(misInOperations(), http.get("*/api/v1/crm/transactions/", ({ request }) => {
      statuses.push(new URL(request.url).searchParams.get("status"));
      return HttpResponse.json(page([TXN, { ...TXN, id: 4, external_ref: "SIP-2", status: "VERIFIED", evidence_ref: "CAMS-1" }]));
    }));
    renderApp("/crm/transactions");
    const table = await screen.findByRole("table", { name: "Business transactions" });
    expect(await within(table).findByText("Not verified")).toBeInTheDocument();
    expect(within(table).getByText("Verified")).toBeInTheDocument();
    expect(within(table).queryByText("SUBMITTED")).toBeNull();
    expect(statuses[0]).toBe("SUBMITTED");
  });

  it("shows a client whose KYC is not completed as Not verified", async () => {
    const CLIENT: ClientRow = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "XXXXXX3210", email: "", city: "Jaipur",
      client_type: null, potential: null, kyc_status: "PENDING", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
      onboarded_at: "2026-10-18T10:00:00Z", version: 1 };
    server.use(signedInAs("Admin"), http.get("*/api/v1/clients/", () => HttpResponse.json(page([
      CLIENT, { ...CLIENT, id: 2, client_code: "CFS-00002", name: "Bina Shah", kyc_status: "COMPLETED" },
      { ...CLIENT, id: 3, client_code: "CFS-00003", name: "Chetan Rao", kyc_status: "UNKNOWN" },
    ]))));
    renderApp("/clients");
    expect(await screen.findByText("Not verified (KYC pending)")).toBeInTheDocument();
    expect(screen.getByText("Verified (KYC completed)")).toBeInTheDocument();
    expect(screen.getByText("Not verified (KYC not recorded)")).toBeInTheDocument();
  });
});

describe("Incentive payment date (IST)", () => {
  it("records the IST business date even when UTC is still on the previous day", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-30T19:00:00Z")); // 1 Dec 2026, 00:30 IST
    const STATEMENT: IncentiveStatement = { id: 6, employee: 5, employee_name: "Ravi RM", year: 2026, month: 12, plan: 2,
      plan_code: "RM_INCENTIVE", plan_version: 1, status: "APPROVED", kra_score: "8.00", eligible: true, ineligible_reason: "",
      total_amount: "23000.00", lines: [], calculated_at: "2027-01-05T10:00:00Z", approved_at: "2027-01-06T10:00:00Z",
      hold_reason: "", version: 5, payment: null };
    let body: Record<string, unknown> | null = null;
    server.use(signedInAsRoles("Admin", "Boss"),
      http.get("*/api/v1/incentives/plans/", () => HttpResponse.json([])),
      http.get("*/api/v1/incentives/statements/", () => HttpResponse.json(page([STATEMENT]))),
      http.post("*/api/v1/incentives/statements/6/pay/", async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...STATEMENT, status: "PAID" });
      }));
    renderApp("/incentives");
    await userEvent.type(await screen.findByLabelText("Payment reference"), "NEFT-42");
    await userEvent.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(body).toEqual({ version: 5, paid_on: "2026-12-01", payment_ref: "NEFT-42" }));
  });
});

describe("KPI actuals: entered list (MIS)", () => {
  const EMPLOYEE: EligibleActualEmployee = { id: 42, full_name: "Rahul Verma", department: "OPS", department_name: "Operations", plan: "OPERATIONS_KRA v2" };
  const COMPONENTS: EligibleActualComponents = { employee: 42, year: 2026, month: 10, plan: "OPERATIONS_KRA v2", month_finalized: false, components: [
    { component: 9, label: "Revenue leakage", kpi_code: "REV", kpi_name: "Revenue", line: "Revenue", unit: "INR", target_value: null,
      target_basis: "PER_MONTH", current_value: "120.0000", current_evidence_ref: "Ledger v2", current_entered_at: "2026-11-02T10:00:00Z" },
  ] };
  const ENTRIES: KpiActualEntryRow[] = [
    { id: 1, employee: 42, year: 2026, month: 10, component: 9, component_label: "Revenue leakage", actual_value: "100.0000",
      evidence_ref: "Ledger v1", note: "", entered_by: "mis@example.com", entered_at: "2026-11-01T10:00:00Z", supersedes: null },
    { id: 2, employee: 42, year: 2026, month: 10, component: 9, component_label: "Revenue leakage", actual_value: "120.0000",
      evidence_ref: "Ledger v2", note: "Corrected total", entered_by: "mis@example.com", entered_at: "2026-11-02T10:00:00Z", supersedes: 1 },
  ];

  it("lists every entry of the employee-month and marks the superseded one", async () => {
    const asked: string[] = [];
    server.use(signedInAs("MIS Executive"),
      http.get("*/api/v1/performance/actuals/eligible-employees/", () => HttpResponse.json([EMPLOYEE])),
      http.get("*/api/v1/performance/actuals/eligible-components/", () => HttpResponse.json(COMPONENTS)),
      http.get("*/api/v1/performance/actuals/", ({ request }) => { asked.push(new URL(request.url).search); return HttpResponse.json(ENTRIES); }));
    renderApp("/performance/actuals");
    fireEvent.change(await screen.findByLabelText("Month"), { target: { value: "2026-10" } });
    await userEvent.click(await screen.findByRole("combobox", { name: "Employee" }));
    await userEvent.click(await screen.findByRole("option", { name: /Rahul Verma/ }));
    const table = await screen.findByRole("table", { name: "Entered actuals for the month" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("Superseded by a correction")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Current")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Corrected total")).toBeInTheDocument();
    expect(asked[0]).toContain("employee=42");
    expect(asked[0]).toContain("month=10");
  });
});

describe("Duplicate mobile approval (D-18, Admin)", () => {
  const DETAIL: LeadDetail = { insurance_type: null, insurance_type_details: "",
    id: 7, ref: "L-000007", name: "Asha Verma", phone: "+91 98765 43210", email: "", city: "Jaipur", product_interest: "",
    stage: "ASSIGNED", assigned_rm: 5, assigned_rm_name: "Ravi RM", rm_inactive_reason: null, version: 2,
    created_at: "2026-10-13T05:00:00Z", marketing_remarks: "", assigned_at: "2026-10-14T05:00:00Z", events: [], assignments: [],
    call_history: [], next_followup_at: null,
  };

  it("lets Admin approve one number for one assigned lead, with a reason", async () => {
    let sent: Record<string, unknown> | null = null;
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)),
      http.post("*/api/v1/leads/7/duplicate-mobile-override/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 1, lead: 7, masked_mobile: "XXXXXX3210", reason: "Spouse shares the number",
          approved_at: "2026-10-27T10:00:00Z", consumed_at: null }, { status: 201 });
      }));
    renderApp("/leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Approve duplicate mobile" }));
    const box = screen.getByRole("dialog");
    const approve = within(box).getByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    await userEvent.type(within(box).getByLabelText(/Mobile number to approve/), "9876543210");
    await userEvent.type(within(box).getByLabelText(/Reason/), "Spouse shares the number");
    await userEvent.click(approve);
    await waitFor(() => expect(sent).toEqual({ mobile: "9876543210", reason: "Spouse shares the number" }));
    expect(await within(box).findByText(/Approved\. The Relationship Manager can now convert/)).toBeInTheDocument();
  });

  it("is not offered to the Digital Marketing Executive, nor on a lead that is not assigned", async () => {
    server.use(signedInAs("Digital Marketing Executive"), http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)));
    const first = renderApp("/leads/7");
    expect(await screen.findByRole("heading", { name: /L-000007/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve duplicate mobile" })).toBeNull();
    first.unmount();
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/7/", () => HttpResponse.json({ ...DETAIL, stage: "UNASSIGNED", assigned_rm: null, assigned_rm_name: null })));
    renderApp("/leads/7");
    expect(await screen.findByRole("heading", { name: /L-000007/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve duplicate mobile" })).toBeNull();
  });
});

describe("RM month summary (My dashboard)", () => {
  const SUMMARY: RmSummary = { employee: 5, employee_name: "Ravi RM", year: 2026, month: 10, period_state: "CLOSED", open_opportunities: 2,
    transactions: { SUBMITTED: 1, VERIFIED: 3, REJECTED: 0, REVERSED: 0 }, note: "Measured actuals (not a score).",
    metrics: [
      { code: "RM_R01", label: "R01 SIP booked", unit: "INR", actual: "250000.000000", na_reason: "", detail: {} },
      { code: "RM_R05", label: "R05 Meeting-to-closure", unit: "PERCENT", actual: "12.500000", na_reason: "", detail: {} },
      { code: "RM_R06", label: "R06 Stale pipeline", unit: "PERCENT", actual: null, na_reason: "NO_OPEN_OPPORTUNITIES", detail: {} },
    ] };

  it("formats values in their unit, labels the figures as live and names transaction states plainly", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json(SUMMARY)));
    renderApp("/crm/my-dashboard");
    const table = await screen.findByRole("table", { name: "Ravi RM measured actuals" });
    expect(within(table).getByText("₹2,50,000")).toBeInTheDocument();
    expect(within(table).getByText("12.5%")).toBeInTheDocument();
    expect(within(table).getByText("no open opportunities (N/A)")).toBeInTheDocument();
    expect(within(table).queryByText("INR")).toBeNull();
    expect(screen.getByText(/not verified 1 · verified 3/)).toBeInTheDocument();
    expect(screen.getByText(/Live figures, measured each time you open this page/)).toBeInTheDocument();
  });

  it("explains a login without an employee record instead of showing a raw 404", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/dashboard/me/", () =>
      HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 })));
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText(/so the month summary is not available/)).toBeInTheDocument();
    expect(screen.queryByText("Not found.")).toBeNull();
  });
});
