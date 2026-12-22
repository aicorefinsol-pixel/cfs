import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { qualified } from "../insurance/clientPolicy.fixtures";
import type { LeadBlock, LeadRow, LoanCaseView, SlaClock } from "./leadHubApi";

const emp = (id: number, n: string) => ({ id, full_name: n });
const sla = (over: Partial<SlaClock> = {}): SlaClock => ({
  id: 11, stage: "LOAN_P4_2", label: "Loan Manager first contact", cycle: 1, started_at: "2026-12-07T04:00:00Z", due_at: "2026-12-07T06:00:00Z",
  completed_at: null, clock: "WORKING", hours: 2, working_days: null, state: "RUNNING", seconds_remaining: 5400, overdue_seconds: 0,
  server_now: "2026-12-07T04:30:00Z", employee: emp(9, "Lena Loan"), responsible: emp(9, "Lena Loan"), completed_by: null,
  overdue_flagged_at: null, reason: null, reason_required: false, ...over,
});
const row = (over: Partial<LeadRow> = {}): LeadRow => ({
  id: 5, lead_no: "LD-000005", name: "Meera Shah", product: "LOAN", workflow: "STANDARD", stage: "CONTACTED", stage_label: "Contacted",
  status: "IN_PROGRESS", source_employee: emp(7, "Ravi Source"), assigned_rm: emp(8, "Rhea RM"), processing_employee: emp(9, "Lena Loan"),
  parent_lead_no: null, expected_value: null, current_clock: sla(), overdue: false, created_at: "2026-12-07T04:00:00Z", actual_amount: null, converted: false, payment_status: null, existing_client_id: null, origin: "LEADS", ...over,
});
const loan = (over: Partial<LoanCaseView> = {}): LoanCaseView => ({
  case_id: 1, version: 1, referring_rm: emp(8, "Rhea RM"), loan_need: "Home loan", documents_held: [], checklist: [], checklist_ref: "",
  outstanding: [], checklist_sent_at: null, last_client_response_at: null, silence_since: null, rm_informed_at: null, file_complete_at: null,
  p6_started_at: null, p6_stage: null, bucket: "LEAD", references: {}, review_refs: ["P4.7"],
  abilities: { send_checklist: true, record_chase: false, inform_rm: false, rm_record_documents: false, confirm_complete: false }, log: [], ...over,
});
const block = (over: Partial<LeadBlock> = {}): LeadBlock => ({
  lead_no: "LD-000005", workflow: "STANDARD", origin: "EMPLOYEE", assigned_rm: emp(8, "Rhea RM"), existing_client: null, parent: null, requests: [],
  slas: [sla()], abilities: {}, work_credits: [], role_of_viewer: "processor", loan: loan(), ...over,
});
const ws = (lead: LeadBlock) => ({ id: 5, version: 4, lead, info: { stage: "CONTACTED", status: "IN_PROGRESS", name: "Meera Shah" }, business_transactions: [], insurance_record: null, credit: null });

describe("Lead management lists", () => {
  it("asks the server for the Sent by me and Received views, and only Admin gets All", async () => {
    const views: string[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/lead-management/", ({ request }) => {
        views.push(new URL(request.url).searchParams.get("view") ?? "");
        return HttpResponse.json({ results: [row()] });
      }),
    );
    renderApp("/business-leads");
    expect(await screen.findByText("LD-000005", { exact: false })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "All pipeline" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Sent by me" }));
    await waitFor(() => expect(views).toContain("sent"));
    expect(views[0]).toBe("received");
  });

  it("Admin sees the All pipeline tab", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/lead-management/", () => HttpResponse.json({ results: [] })));
    renderApp("/business-leads");
    expect(await screen.findByRole("tab", { name: "All pipeline" })).toBeInTheDocument();
    expect(await screen.findByText("No CFS Pipeline entries in this view.")).toBeInTheDocument();
  });
});

describe("Lead workspace", () => {
  beforeEach(() => { server.use(http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([]))); });
  it("shows the server countdown, the Loan Manager checklist form, and posts the lead version", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(ws(block()))),
      http.post("*/api/v1/lead-management/5/loan/checklist/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ok: true });
      }),
    );
    renderApp("/business-leads/5");
    expect(await screen.findByText(/Loan Manager first contact: 1h 30m left/)).toBeInTheDocument();
    expect(screen.getByText(/Referring RM: Rhea RM/)).toBeInTheDocument();
    const form = await screen.findByRole("form", { name: "Send document checklist to client and RM" });
    await userEvent.type(within(form).getByLabelText(/Documents required/), "PAN{enter}Aadhaar");
    await userEvent.click(within(form).getByRole("combobox", { name: /Channel/ }));
    await userEvent.click(await screen.findByRole("option", { name: "WHATSAPP" }));
    await userEvent.click(within(form).getByRole("button", { name: "Record checklist sent" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ version: 4, checklist: ["PAN", "Aadhaar"], channel: "WHATSAPP" });
  });

  it("hides every action form the server did not allow, and shows overdue as server state", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(ws(block({
        role_of_viewer: "viewer", loan: loan({ abilities: { send_checklist: false, record_chase: false, inform_rm: false, rm_record_documents: false, confirm_complete: false } }),
        slas: [sla({ state: "OVERDUE", seconds_remaining: 0, overdue_seconds: 3600 })],
      })))),
    );
    renderApp("/business-leads/5");
    expect(await screen.findByText(/Loan Manager first contact: overdue 1h 00m/)).toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    expect(screen.getByText("View only")).toBeInTheDocument();
  });

  it("the holder submits an overdue reason", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(ws(block({
        loan: null, abilities: { can_submit_overdue_reason: true },
        slas: [sla({ state: "OVERDUE", seconds_remaining: 0, overdue_seconds: 60, reason_required: true })],
      })))),
      http.post("*/api/v1/lead-management/sla/11/reason/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ok: true });
      }),
    );
    renderApp("/business-leads/5");
    const form = await screen.findByRole("form", { name: "Overdue reason Loan Manager first contact" });
    await userEvent.type(within(form).getByLabelText(/Reason/), "Client unreachable");
    await userEvent.click(within(form).getByRole("button", { name: "Submit reason" }));
    await waitFor(() => expect(posted).toEqual([{ reason: "Client unreachable" }]));
  });
});

describe("Admin lead reports and renewal calendar", () => {
  it("shows the overdue report with reason state", async () => {
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/lead-management/overdue/", () => HttpResponse.json({ results: [{ ...sla({ state: "OVERDUE", overdue_seconds: 7200 }), lead_id: 5, lead_no: "LD-000005", lead_name: "Meera Shah", product: "LOAN" }] })),
    );
    renderApp("/business-leads?view=reports");
    expect(await screen.findByText("Not given")).toBeInTheDocument();
    const t = screen.getByRole("table", { name: "Overdue stages" });
    expect(within(t).getByText("2h 00m")).toBeInTheDocument();
  });

  it("shows the contribution report with the common target and counts, not business credit, for work", async () => {
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/lead-management/contribution/", () => HttpResponse.json({
        quarter_start: "2026-10-01", quarter_end: "2026-12-31", quarter_label: "Q3 FY26-27", scope: "all", note: "Achieved = credited source-employee business only.",
        products: [{ product: "LOAN", code: "I17", unit: "count", target: "5", min_average_ticket: null, achieved: "2", achieved_amount: "4500000", converted: 2, pending_count: 1, pending_value: "0", remaining: "3", pct: "40.0", failed: 0, in_qualification: 0 }],
        employees: [{ employee: emp(7, "Ravi Source"), by_product: { LOAN: { amount: "4500000", converted: 2 } } }], departments: [],
        work_credits: [{ employee: emp(9, "Lena Loan"), role: "LOAN_MGR", done: 3, on_time: 2, late: 1 }],
      })),
    );
    renderApp("/business-leads?view=reports");
    await userEvent.click(await screen.findByRole("tab", { name: "Contribution" }));
    const t = await screen.findByRole("table", { name: "Product targets" });
    expect(within(t).getByText("5 cases")).toBeInTheDocument();
    expect(within(t).getByText("2 cases")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Work credits" })).getByText("LOAN_MGR")).toBeInTheDocument();
  });

  it("renders the renewal calendar for a month and lists cases for a day", async () => {
    const months: string[] = [];
    server.use(
      qualified(),
      http.get("*/api/v1/insurance/renewals/calendar/", ({ request }) => {
        months.push(new URL(request.url).searchParams.get("month") ?? "");
        return HttpResponse.json({
          month: "2026-12", label: "December 2026", previous: "2026-11", next: "2027-01", first_weekday: 1, days_in_month: 31, today: "2026-12-07",
          summary: { total: 2, open: 1, renewed: 1, declined: 0, lost: 0, overdue: 1 },
          days: [{ date: "2026-12-10", total: 2, open: 1, renewed: 1, declined: 0, lost: 0, overdue: 1,
            cases: [{ id: 3, policy: { policy_number: "POL-9" }, due_date: "2026-12-10", status: "OPEN", status_label: "Open", assigned_to: emp(4, "Ira Ins"), overdue_at: "2026-12-11T00:00:00Z" }] }],
        });
      }),
    );
    renderApp("/insurance/renewals/calendar");
    expect(await screen.findByText("December 2026")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "2026-12-10: 2 renewals due, 1 overdue" }));
    expect(await screen.findByText("POL-9")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(months).toContain("2027-01"));
  });
});

describe("Target setup", () => {
  it("Admin adds a new version of a common target; Loan carries a count and a minimum ticket", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/sourcing/targets/", () => HttpResponse.json([{ id: 1, code: "I17", effective_from: "2026-10-01", version: 1, target_value: "5", min_average_ticket: "2500000", weight: "0.125", reason: "" }])),
      http.post("*/api/v1/sourcing/targets/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 2 }, { status: 201 });
      }),
    );
    renderApp("/business-leads?view=reports");
    await userEvent.click(await screen.findByRole("tab", { name: "Target setup" }));
    expect(await screen.findByText("5 cases")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Set target" });
    await userEvent.selectOptions(within(form).getByLabelText("Target code"), "I17");
    await userEvent.type(within(form).getByLabelText(/Quarter start/), "2027-01-01");
    await userEvent.type(within(form).getByLabelText(/Target \(number of disbursals\)/), "6");
    await userEvent.type(within(form).getByLabelText(/Minimum average ticket/), "3000000");
    await userEvent.click(within(form).getByRole("button", { name: "Save new version" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ code: "I17", effective_from: "2027-01-01", target_value: "6", min_average_ticket: "3000000" });
  });
});
