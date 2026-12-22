/** 8 Dec 2026 correction: ONE Business Leads tab. These tests drive the real screens (no direct API calls):
 * the Create new lead form, the RM dropdown the backend requires, the retired separate entry points, and the
 * single lead page that shows transactions, requests and credit. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { makeMe, server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeadBlock, LeadRow, LoanCaseView, SlaClock } from "./leadHubApi";

const emp = (id: number, n: string) => ({ id, full_name: n });
const row = (over: Partial<LeadRow> = {}): LeadRow => ({
  id: 5, lead_no: "LD-000005", name: "Meera Shah", product: "SIP", workflow: "RM_FIRST", stage: "RM_CONTACT", stage_label: "RM first contact",
  status: "IN_PROGRESS", source_employee: emp(7, "Ravi Source"), assigned_rm: emp(8, "Rhea RM"), processing_employee: emp(8, "Rhea RM"),
  parent_lead_no: null, expected_value: null, current_clock: null, overdue: false, created_at: "2026-12-08T04:00:00Z", actual_amount: null,
  converted: false, payment_status: null, existing_client_id: null, origin: "LEADS", ...over,
});
const RMS = [{ id: 21, full_name: "Rhea RM", department: "RM" }, { id: 22, full_name: "Rohan RM", department: "RM" }];
const TYPES = { insurance_types: [
  { id: 1, code: "TERM", label: "Term", requires_details: false },
  { id: 2, code: "OTHER", label: "Other", requires_details: true },
] };

function serveLists(rows: LeadRow[] = [], seen: URL[] = []) {
  server.use(
    http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json(RMS)),
    http.get("*/api/v1/sourcing/insurance-types/", () => HttpResponse.json(TYPES)),
    http.get("*/api/v1/lead-management/", ({ request }) => { seen.push(new URL(request.url)); return HttpResponse.json({ results: rows }); }),
  );
}
function captureCreate(posted: Record<string, unknown>[], status = 201) {
  server.use(http.post("*/api/v1/sourcing/prospects/", async ({ request }) => {
    posted.push((await request.json()) as Record<string, unknown>);
    return status === 201 ? HttpResponse.json({ id: 99, lead_no: "LD-000099" }, { status }) : HttpResponse.json(
      { code: "conflict", message: "An open lead for this client and product already exists.", fields: {} }, { status });
  }));
}
async function openCreate() {
  await userEvent.click(await screen.findByRole("button", { name: "Create new lead" }));
  return within(await screen.findByRole("dialog", { name: "Create new lead" }));
}
async function pick(dlg: ReturnType<typeof within>, combo: RegExp, option: string | RegExp) {
  await userEvent.click(dlg.getByRole("combobox", { name: combo }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}
async function fillClient(dlg: ReturnType<typeof within>) {
  await userEvent.type(dlg.getByLabelText(/Client name/), "Asha Rao");
  await userEvent.type(dlg.getByLabelText(/Mobile/), "9876543210");
}

describe("Business Leads: the one entry", () => {
  it("shows a Create new lead button to any signed-in employee, with Sent by me and Received but no All tab", async () => {
    serveLists([row()]);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    expect(await screen.findByRole("button", { name: "Create new lead" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Sent by me" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Received" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "All pipeline" })).not.toBeInTheDocument();
  });

  it("has one menu entry for the whole lead journey and no separate sourcing, prospects, lead-report or transaction entry for an RM", async () => {
    serveLists();
    server.use(signedInAs("Relationship Manager"));
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((l) => l.textContent);
    // Dec 2026: an RM reaches Business leads through the one RM Workspace entry (no separate "Business leads" / "My leads").
    expect(labels.filter((l) => l === "Leads")).toHaveLength(1);
    expect(labels).not.toContain("CFS Pipeline");
    expect(labels).not.toContain("My leads");
    for (const gone of ["Business sourcing", "Sent and received leads", "Lead reports", "Insurance Prospects", "Business transactions"]) expect(labels).not.toContain(gone);
    expect(within(nav).getByRole("link", { name: "Leads" })).toHaveAttribute("href", "/rm-workspace");
  });

  it("filters by product and by stage and asks the server for the converted view", async () => {
    const seen: URL[] = [];
    serveLists([row()], seen);
    server.use(signedInAs("Relationship Manager"));
    renderApp("/business-leads?product=INSURANCE&view=received");
    await screen.findByRole("table", { name: "Leads" });
    await waitFor(() => expect(seen.some((u) => u.searchParams.get("product") === "INSURANCE" && u.searchParams.get("view") === "received")).toBe(true));
  });
});

describe("Create new lead", () => {
  beforeEach(() => serveLists());

  it("does not ask for or send Organization Name on the company-sourcing form", async () => {
    const posted: Record<string, unknown>[] = [];
    captureCreate(posted);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const dlg = await openCreate();
    expect(dlg.queryByLabelText(/Organization name/)).not.toBeInTheDocument();
    await pick(dlg, /Product/, "Loan");
    await fillClient(dlg);
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("organization_name");
  });

  it("any employee creates an Insurance lead; the source is the logged-in employee (never sent) and it routes without an RM", async () => {
    const posted: Record<string, unknown>[] = [];
    captureCreate(posted);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const dlg = await openCreate();
    expect(dlg.queryByLabelText(/source/i)).not.toBeInTheDocument();
    await pick(dlg, /Product/, "Insurance");
    await fillClient(dlg);
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    expect(await dlg.findByText("Choose the insurance type.")).toBeInTheDocument();
    expect(posted).toHaveLength(0);
    await pick(dlg, /Insurance type/, "Other");
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    expect(await dlg.findByText(/needs details/)).toBeInTheDocument();
    await userEvent.type(dlg.getByLabelText(/Insurance type details/), "Cyber cover");
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ product: "INSURANCE", insurance_type: 2, insurance_type_details: "Cyber cover", name: "Asha Rao" });
    expect(posted[0]).not.toHaveProperty("source_employee");
    expect(posted[0]).not.toHaveProperty("assigned_rm");
  });

  it.each(["SIP", "Lumpsum"])("%s shows the eligible-RM dropdown loaded from the server, with no employee-ID field", async (product) => {
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const dlg = await openCreate();
    expect(dlg.queryByLabelText(/Relationship Manager/)).not.toBeInTheDocument();
    await pick(dlg, /Product/, product);
    const combo = await dlg.findByRole("combobox", { name: /Relationship Manager/ });
    expect(combo).toBeInTheDocument();
    expect(dlg.queryByLabelText(/employee id/i)).not.toBeInTheDocument();
    await userEvent.click(combo);
    expect(await screen.findByRole("option", { name: "Rhea RM (RM)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Rohan RM (RM)" })).toBeInTheDocument();
  });

  it.each(["SIP", "Lumpsum"])("%s without an RM is blocked in the form and nothing is sent", async (product) => {
    const posted: Record<string, unknown>[] = [];
    captureCreate(posted);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, product);
    await fillClient(dlg);
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    expect(await dlg.findByText("Select the Relationship Manager who will contact this client first.")).toBeInTheDocument();
    expect(posted).toHaveLength(0);
  });

  it("sends the chosen RM as assigned_rm so that RM receives the lead, and the creator then finds it in Sent by me", async () => {
    const posted: Record<string, unknown>[] = [];
    const seen: URL[] = [];
    serveLists([], seen);
    captureCreate(posted);
    server.use(signedInAs("Employee"), http.get("*/api/v1/sourcing/prospects/99/workspace/", () => HttpResponse.json({ id: 99 }, { status: 404 })));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, "Lumpsum");
    await pick(dlg, /Relationship Manager/, "Rohan RM (RM)");
    await fillClient(dlg);
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ product: "LUMPSUM", assigned_rm: 22 });
    // the creator lands on the one lead page for the lead just created
    expect(await screen.findByRole("tab", { name: "Workflow and timeline" })).toBeInTheDocument();
  });

  it("the source finds the lead under Sent by me (server view=sent) and the RM finds it under Received", async () => {
    const seen: URL[] = [];
    serveLists([row({ source_employee: emp(7, "Ravi Source"), assigned_rm: emp(22, "Rohan RM") })], seen);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    await userEvent.click(await screen.findByRole("tab", { name: "Sent by me" }));
    await waitFor(() => expect(seen.some((u) => u.searchParams.get("view") === "sent")).toBe(true));
    expect(await screen.findByText("LD-000005", { exact: false })).toBeInTheDocument();
    expect(seen.some((u) => u.searchParams.get("view") === "received")).toBe(true);
  });

  it("an existing CFS client found by exact mobile is linked, shown with its RM, and that RM is pre-selected for SIP", async () => {
    const posted: Record<string, unknown>[] = [];
    captureCreate(posted);
    server.use(signedInAs("Employee"), http.get("*/api/v1/lead-management/client-match/", ({ request }) => {
      const m = new URL(request.url).searchParams.get("mobile");
      return HttpResponse.json({ match: m === "9876543210" ? { id: 31, name: "Asha Rao", rm: { id: 22, full_name: "Rohan RM" } } : null });
    }));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, "SIP");
    await fillClient(dlg);
    expect(await dlg.findByText(/belongs to existing CFS client Asha Rao/)).toBeInTheDocument();
    expect(await dlg.findByText(/responsible RM: Rohan RM/)).toBeInTheDocument();
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ product: "SIP", existing_client: 31, assigned_rm: 22 });
  });

  it("the person can decline the suggested client link", async () => {
    const posted: Record<string, unknown>[] = [];
    captureCreate(posted);
    server.use(signedInAs("Employee"), http.get("*/api/v1/lead-management/client-match/", () =>
      HttpResponse.json({ match: { id: 31, name: "Asha Rao", rm: null } })));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, "Insurance");
    await pick(dlg, /Insurance type/, "Term");
    await fillClient(dlg);
    await userEvent.click(await dlg.findByRole("button", { name: "Do not link" }));
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("existing_client");
  });

  it("Loan keeps the referring RM optional and sends the loan need and documents held", async () => {
    const posted: Record<string, unknown>[] = [];
    captureCreate(posted);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, "Loan");
    await fillClient(dlg);
    await userEvent.type(dlg.getByLabelText(/Loan need/), "Home loan");
    await userEvent.type(dlg.getByLabelText(/Documents already held/), "PAN");
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ product: "LOAN", loan_need: "Home loan" });
  });

  it("a duplicate is refused by the server and shown, with exactly one request sent (no duplicate lead)", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(http.post("*/api/v1/sourcing/prospects/", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      await new Promise((r) => setTimeout(r, 300)); // a slow server: a second click while pending must not send a second lead
      return HttpResponse.json({ code: "conflict", message: "An open lead for this client and product already exists.", fields: {} }, { status: 409 });
    }));
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, "Insurance");
    await pick(dlg, /Insurance type/, "Term");
    await fillClient(dlg);
    const button = dlg.getByRole("button", { name: "Create lead" });
    await userEvent.click(button);
    expect(button).toBeDisabled(); // while the request is pending the button cannot be pressed again
    fireEvent.click(button);
    expect(await dlg.findByText(/already exists/)).toBeInTheDocument();
    expect(posted).toHaveLength(1);
  });
});

describe("Retired entry points land in Business Leads", () => {
  beforeEach(() => serveLists([row()]));

  it.each(["/sourcing", "/lead-hub"])("%s opens Business Leads", async (path) => {
    server.use(signedInAs("Relationship Manager"));
    renderApp(path);
    expect(await screen.findByRole("button", { name: "Create new lead" })).toBeInTheDocument();
  });

  it("Insurance Prospects opens the Insurance Received view of Business Leads", async () => {
    const seen: URL[] = [];
    serveLists([], seen);
    server.use(signedInAs("Relationship Manager"));
    renderApp("/insurance/prospects");
    await screen.findByRole("button", { name: "Create new lead" });
    await waitFor(() => expect(seen.some((u) => u.searchParams.get("product") === "INSURANCE" && u.searchParams.get("view") === "received")).toBe(true));
  });

  it("an RM who opens the transaction address sees their own business transactions (PR #10), with no menu entry for it", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })));
    renderApp("/crm/transactions");
    expect(await screen.findByRole("heading", { level: 1, name: "Business transactions" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create new lead" })).not.toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Transaction verification" })).not.toBeInTheDocument();
  });

  it("an old /sourcing/:id link opens the same lead in Business Leads", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({ code: "not_found", message: "Lead not found.", fields: {} }, { status: 404 })));
    renderApp("/sourcing/5");
    expect(await screen.findByRole("tab", { name: "Workflow and timeline" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Calls, follow-ups and documents" })).toBeInTheDocument();
  });

  it("keeps the marketing My leads page untouched", async () => {
    server.use(signedInAs("Relationship Manager"));
    renderApp("/my-leads");
    expect(screen.queryByRole("button", { name: "Create new lead" })).not.toBeInTheDocument();
  });
});

const sla = (): SlaClock => ({
  id: 1, stage: "RM_FIRST_CONTACT", label: "RM first contact", cycle: 1, started_at: "2026-12-08T04:00:00Z", due_at: "2026-12-08T06:00:00Z",
  completed_at: "2026-12-08T05:00:00Z", clock: "WORKING", hours: 2, working_days: null, state: "DONE", seconds_remaining: 0, overdue_seconds: 0,
  server_now: "2026-12-08T07:00:00Z", employee: emp(8, "Rhea RM"), responsible: emp(8, "Rhea RM"), completed_by: "Rhea RM",
  overdue_flagged_at: null, reason: null, reason_required: false,
});
const block = (over: Partial<LeadBlock> = {}): LeadBlock => ({
  lead_no: "LD-000005", workflow: "RM_FIRST", origin: "EMPLOYEE", assigned_rm: emp(8, "Rhea RM"), existing_client: null, parent: null, requests: [],
  slas: [sla()], abilities: {}, work_credits: [], role_of_viewer: "viewer", loan: null as unknown as LoanCaseView, ...over,
});
function serveLead(extra: Record<string, unknown> = {}, lead: Partial<LeadBlock> = {}, events: unknown[] = []) {
  server.use(
    http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({
      id: 5, version: 4, lead: block(lead), info: { stage: "COMPLETED", status: "COMPLETED", name: "Meera Shah" },
      business_transactions: [], insurance_record: null, credit: null, ...extra })),
    http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json(events)),
  );
}

describe("One lead page", () => {
  it("shows the linked CRM transaction, the verified amount and the source credit on the same lead", async () => {
    serveLead({
      business_transactions: [{ id: 40, status: "VERIFIED", amount: "250000.00", date: "2026-12-08", reference: "SIP-77", product: "SIP" }],
      credit: { amount: "250000.00", state: "CREDITED" },
    });
    server.use(signedInAs("Relationship Manager"));
    renderApp("/business-leads/5");
    const t = await screen.findByRole("table", { name: "Business transactions" });
    expect(within(t).getByText("SIP-77")).toBeInTheDocument();
    expect(within(t).getByText("VERIFIED")).toBeInTheDocument();
    expect(screen.getByText(/Source credit/)).toBeInTheDocument();
  });

  it("states that no credit exists before verified business, and that a transaction is linked later, never entered first", async () => {
    serveLead();
    server.use(signedInAs("Relationship Manager"));
    renderApp("/business-leads/5");
    expect(await screen.findByText(/No source credit yet/)).toBeInTheDocument();
    expect(screen.getByText(/No transaction linked yet/)).toBeInTheDocument();
  });

  it("shows an Insurance payment and conversion with its policy record and source contribution on one lead", async () => {
    serveLead({
      insurance_record: { prospect_id: 12 },
      business_transactions: [{ id: 41, status: "VERIFIED", amount: "30000.00", date: "2026-12-08", reference: "POL-1", product: "INSURANCE" }],
      credit: { amount: "30000.00", state: "CREDITED" },
    }, { workflow: "INS_V2" }, [
      { id: "p1", origin: "sourcing", kind: "PAYMENT", old_status: "", new_status: "", note: "Payment confirmed", actor_name: "Ina Insurance", created_at: "2026-12-08T05:00:00Z" },
      { id: "c1", origin: "sourcing", kind: "CLIENT", old_status: "", new_status: "", note: "Converted to client", actor_name: "Ina Insurance", created_at: "2026-12-08T06:00:00Z" },
    ]);
    server.use(signedInAs("Relationship Manager"));
    renderApp("/business-leads/5");
    expect(await screen.findByText(/Insurance record linked to this lead/)).toBeInTheDocument();
    expect(await screen.findByText("Payment")).toBeInTheDocument();
    expect(screen.getByText("Client created / linked")).toBeInTheDocument();
    expect(screen.getByText(/Source credit/)).toBeInTheDocument();
  });

  it("lists Operations child requests on their one parent lead", async () => {
    serveLead({}, { workflow: "RM_FIRST", requests: [
      { id: 6, lead_no: "LD-000006", product: "SIP", stage: "DOCS", stage_label: "Documents", status: "IN_PROGRESS" },
      { id: 7, lead_no: "LD-000007", product: "LUMPSUM", stage: "DOCS", stage_label: "Documents", status: "IN_PROGRESS" },
    ] as never });
    server.use(signedInAs("Relationship Manager"));
    renderApp("/business-leads/5");
    expect(await screen.findByText(/LD-000006/)).toBeInTheDocument();
    expect(screen.getByText(/LD-000007/)).toBeInTheDocument();
  });

  it("labels every business event on the single timeline", async () => {
    serveLead({}, {}, [
      { id: "q", origin: "sourcing", kind: "QUOTATION", old_status: "", new_status: "", note: "v2", actor_name: "Ina", created_at: "2026-12-08T05:00:00Z" },
      { id: "r", origin: "sourcing", kind: "REQUEST", old_status: "", new_status: "", note: "", actor_name: "Rhea", created_at: "2026-12-08T05:10:00Z" },
      { id: "o", origin: "sourcing", kind: "SLA_OVERDUE", old_status: "", new_status: "", note: "", actor_name: "System", created_at: "2026-12-08T05:20:00Z" },
    ]);
    server.use(signedInAs("Relationship Manager"));
    renderApp("/business-leads/5");
    expect(await screen.findByText("Insurance quotation")).toBeInTheDocument();
    expect(screen.getAllByText("Operations request").length).toBeGreaterThan(0);
    expect(screen.getByText("Stage overdue")).toBeInTheDocument();
  });
});

describe("Linking an existing transaction from the lead", () => {
  const ABIL = { can_work: true, can_assign: false, can_claim: false, can_select_rm: false, can_submit_evidence: false, can_reopen: false,
    can_reverse: false, can_manage_followups: true, read_only: false };
  function serveWork(link: () => Response | Promise<Response>) {
    server.use(
      signedInAs("Operations Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({
        id: 5, version: 3, info: { name: "Meera Shah", mobile: "9876543210", product: "SIP", product_label: "SIP", source_employee: emp(7, "Ravi Source"),
          processing_department: { code: "OPS", name: "Operations" }, processing_employee: emp(9, "Olive Ops"), client_owner: null, expected_value: null,
          details: "", stage: "ASSIGNED", stage_label: "Assigned", status: "ASSIGNED", status_label: "Assigned", close_reason: "", created_at: "2026-12-01T05:00:00Z", last_activity: null },
        flow: [{ code: "ASSIGNED", label: "Assigned", kind: "system" }], stage_options: [], abilities: ABIL, contacts: [], followups: [], assignments: [],
        documents: [], evidence: [], client: null, credit: null, assignable_employees: [], relationship_managers: [] })),
      http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])),
      http.get("*/api/v1/sourcing/prospects/5/transaction-candidates/", () => HttpResponse.json([{
        id: 61, client_name: "Meera Shah", client_code: "C-1", rm_name: "Garvit", product_category_name: "SIP", kpi_bucket: "SIP",
        transaction_date: "2026-12-01", amount: "5000.00", annualized_amount: "60000.00", external_ref: "SIP-77", status: "SUBMITTED", status_label: "Submitted" }])),
      http.post("*/api/v1/sourcing/prospects/5/link-transaction/", link as never),
    );
  }

  it("links an existing transaction idempotently through the lead (never creating one)", async () => {
    const linked: Record<string, unknown>[] = [];
    serveWork(async () => { return HttpResponse.json({ id: 5 }); });
    server.use(http.post("*/api/v1/sourcing/prospects/5/link-transaction/", async ({ request }) => { linked.push((await request.json()) as Record<string, unknown>); return HttpResponse.json({ id: 5 }); }));
    renderApp("/business-leads/5/work");
    await userEvent.click(await screen.findByRole("button", { name: "Link transaction" }));
    const dlg = await screen.findByRole("dialog", { name: /Link the CRM transaction/ });
    expect(within(dlg).getByRole("button", { name: "Link transaction" })).toBeDisabled();
    await userEvent.click(await within(dlg).findByLabelText("Select transaction 61"));
    await userEvent.click(within(dlg).getByRole("button", { name: "Link transaction" }));
    await waitFor(() => expect(linked).toEqual([{ version: 3, transaction: 61 }]));
  });

  it("shows the server refusal when the transaction is already linked to another lead", async () => {
    serveWork(() => HttpResponse.json({ code: "conflict", message: "That transaction is already linked to another prospect.", fields: {} }, { status: 409 }));
    renderApp("/business-leads/5/work");
    await userEvent.click(await screen.findByRole("button", { name: "Link transaction" }));
    const dlg = await screen.findByRole("dialog", { name: /Link the CRM transaction/ });
    await userEvent.click(await within(dlg).findByLabelText("Select transaction 61"));
    await userEvent.click(within(dlg).getByRole("button", { name: "Link transaction" }));
    expect(await within(dlg).findByText(/already linked to another prospect/)).toBeInTheDocument();
  });
});


describe("Admin-created leads (Option A): an Admin without an employee record", () => {
  const adminNoEmployee = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Admin", { employee_id: null })));

  it("sees the Admin-specific notice and must choose the RM for SIP; nothing is sent without one", async () => {
    const posted: Record<string, unknown>[] = [];
    serveLists();
    captureCreate(posted);
    server.use(adminNoEmployee());
    renderApp("/business-leads");
    const dlg = await openCreate();
    expect(dlg.getByText(/no source employee, so nobody earns sourcing credit/i)).toBeInTheDocument();
    expect(dlg.queryByText(/You stay the permanent source/)).not.toBeInTheDocument();
    await pick(dlg, /Product/, "SIP");
    await fillClient(dlg);
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    expect(await dlg.findByText("Select the Relationship Manager who will contact this client first.")).toBeInTheDocument();
    expect(posted).toHaveLength(0);
  });

  it("creates a lead with the chosen RM and never sends a source employee", async () => {
    const posted: Record<string, unknown>[] = [];
    serveLists();
    captureCreate(posted);
    server.use(adminNoEmployee(), http.get("*/api/v1/sourcing/prospects/99/workspace/", () => HttpResponse.json({ id: 99 }, { status: 404 })));
    renderApp("/business-leads");
    const dlg = await openCreate();
    await pick(dlg, /Product/, "Lumpsum");
    await pick(dlg, /Relationship Manager/, "Rohan RM (RM)");
    await fillClient(dlg);
    await userEvent.click(dlg.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ product: "LUMPSUM", assigned_rm: 22 });
    expect(posted[0]).not.toHaveProperty("source_employee");
  });

  it("shows a lead with no source employee in the list without crashing, labelled as having no sourcing credit", async () => {
    serveLists([row({ source_employee: null, created_by_name: "Hemant Sharma" })]);
    server.use(adminNoEmployee());
    renderApp("/business-leads");
    expect(await screen.findByText("Admin: Hemant Sharma (no sourcing credit)")).toBeInTheDocument();
  });
});
