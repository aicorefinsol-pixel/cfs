/** Frontend coverage of the 18 Oct coordinated implementation, part 2: pipeline (R05/R06), IAPs
 * (R12), Admin client actions, incentive placeholder confirmation and holds. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClientDetail, CrmOptions, IapRow, IncentivePlan, IncentiveStatement, OpportunityRow } from "../api/types";
import { server, signedInAs } from "../test/server";
import { renderApp } from "../test/utils";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const OPTIONS: CrmOptions = {
  product_categories: [{ code: "SIP", name: "SIP", kpi_bucket: "SIP", is_active: true }] as unknown as CrmOptions["product_categories"],
  activity_kinds: [], meeting_modes: [],
  iap_types: [{ value: "CORPORATE", label: "Corporate" }, { value: "OTHER", label: "Other" }],
  iap_steps: [{ value: "IDENTIFIED", label: "Identified" }, { value: "CONTACTED", label: "First contact" }, { value: "DELIVERED", label: "Session delivered" }],
  iap_min_attendees: 5,
};
const OPP: OpportunityRow = { id: 8, rm: 5, rm_name: "Ravi RM", client: 1, client_code: "CFS-00001", lead: null, lead_ref: null,
  product_category: "SIP", product_category_name: "SIP", potential_value: "500000.00", expected_close: "2026-12-15", stage: "OPEN",
  notes: "", opened_at: "2026-10-18T10:00:00Z", last_activity_at: null, closed_at: null, close_reason: "", version: 2 };

describe("Pipeline (RM)", () => {
  it("needs a reason to mark an opportunity lost and sends the version", async () => {
    let body: Record<string, unknown> | null = null;
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/opportunities/", () => HttpResponse.json(page([OPP]))),
      http.post("*/api/v1/crm/opportunities/8/close/", async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...OPP, stage: "LOST" });
      }));
    renderApp("/crm/pipeline");
    const table = await screen.findByRole("table", { name: "Opportunities" });
    expect(await within(table).findByText("CFS-00001")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Lost" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Confirm" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason/), "Chose another distributor");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(body).toEqual({ version: 2, stage: "LOST", reason: "Chose another distributor" }));
  });

  it("is listed in the RM's navigation together with IAPs", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/opportunities/", () => HttpResponse.json(page([]))));
    renderApp("/crm/pipeline");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).getByRole("link", { name: "My pipeline" })).toBeInTheDocument(); // Dec 2026: replaces "Pipeline" for an RM
    expect(within(nav).getByRole("link", { name: "IAPs" })).toBeInTheDocument();
  });
});

const IAP: IapRow = { id: 4, rm: 5, rm_name: "Ravi RM", company: "Jaipur Hospital", iap_type: "OTHER", address: "", staff_strength: 120,
  contact_name: "Dr Mehta", contact_designation: "", contact_mobile: "", contact_email: "", current_step: "CONTACTED",
  first_contacted_on: null, next_followup_at: null, created_at: "2026-10-10T10:00:00Z", version: 3,
  sessions: [{ id: 1, held_on: "2026-10-12", attendee_count: 3, attendance_evidence_ref: "A", lead_list_evidence_ref: "B", notes: "", filed_at: "2026-10-12T12:00:00Z", counts_for_kpi: false }] };

describe("IAPs (RM)", () => {
  it("creates an IAP and records a session with its evidence", async () => {
    const posts: { path: string; body: unknown }[] = [];
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([IAP]))),
      http.post("*/api/v1/crm/iaps/", async ({ request }) => { posts.push({ path: "create", body: await request.json() }); return HttpResponse.json(IAP, { status: 201 }); }),
      // Round 2: the mock enforces what record_iap_session enforces (both evidence references),
      // so the test can never pass on a request the real API would refuse.
      http.post("*/api/v1/crm/iaps/4/sessions/", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        posts.push({ path: "session", body });
        const missing = ["attendance_evidence_ref", "lead_list_evidence_ref"].filter((f) => !String(body[f] ?? "").trim());
        if (missing.length) return HttpResponse.json({ code: "validation_error", message: "Invalid input.", fields: Object.fromEntries(missing.map((f) => [f, ["This field is required."]])) }, { status: 400 });
        return HttpResponse.json(IAP.sessions[0], { status: 201 });
      }));
    renderApp("/crm/iaps");
    expect(await screen.findByText(/A session counts for the IAP KPI with at least 5 attendees/)).toBeInTheDocument();
    expect(screen.getByText(/3 attendees · does not count/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New IAP" }));
    let dialog = within(screen.getByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Organisation/), "Acme Corp");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts[0]).toEqual({ path: "create", body: { company: "Acme Corp", iap_type: "OTHER", contact_name: "", contact_mobile: "", staff_strength: null } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Record session" }));
    dialog = within(screen.getByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Attendees/), "12");
    await userEvent.type(dialog.getByLabelText(/Attendance evidence/), "Sheet 12-Oct");
    // Without the lead-list reference the server would refuse: Save stays disabled, nothing is sent.
    expect(dialog.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Lead list evidence/), "Lead list 12-Oct");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts[1]).toMatchObject({ path: "session", body: { attendee_count: 12, attendance_evidence_ref: "Sheet 12-Oct", lead_list_evidence_ref: "Lead list 12-Oct" } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(posts).toHaveLength(2);
  });

  it("keeps the dialog open and shows the server's refusal instead of success", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([IAP]))),
      http.post("*/api/v1/crm/iaps/4/sessions/", () => HttpResponse.json(
        { code: "validation_error", message: "Invalid input.", fields: { held_on: ["Cannot be in the future."] } }, { status: 400 })));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("button", { name: "Record session" }));
    const dialog = within(screen.getByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Attendees/), "9");
    await userEvent.type(dialog.getByLabelText(/Attendance evidence/), "Sheet");
    await userEvent.type(dialog.getByLabelText(/Lead list evidence/), "List");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByText("Cannot be in the future.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

const DETAIL: ClientDetail = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "9876543210", email: "", city: "Jaipur",
  client_type: null, potential: null, kyc_status: "UNKNOWN", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
  onboarded_at: "2026-10-18T10:00:00Z", version: 1, pan: null, kyc_completed_on: null, remarks: "", mobile_override: false,
  source_lead: null, allowed_actions: ["reassign", "deactivate", "record_kyc"], review_due_on: "2027-01-18" };

describe("Client administration (Admin)", () => {
  it("deactivates a client only with a reason", async () => {
    let body: unknown = null;
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/clients/1/", () => HttpResponse.json(DETAIL)),
      http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json([])),
      http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])),
      http.post("*/api/v1/clients/1/deactivate/", async ({ request }) => { body = await request.json(); return HttpResponse.json({ ...DETAIL, is_active: false }); }));
    renderApp("/clients/1");
    expect(await screen.findByRole("button", { name: "Reassign" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New opportunity" })).not.toBeInTheDocument(); // Admin does not work clients
    await userEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    const dialog = within(screen.getByRole("dialog", { name: "Deactivate client" }));
    expect(dialog.getByRole("button", { name: "Confirm" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason/), "Client moved abroad");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm" }));
    // N3 (27 Oct 2026): the version the screen showed travels with the write (stale -> 409).
    await waitFor(() => expect(body).toEqual({ version: 1, reason: "Client moved abroad" }));
  });
});

const PLAN: IncentivePlan = { id: 2, code: "RM_INCENTIVE", version: 1, name: "RM incentive", status: "DRAFT", effective_from: "2026-12-01",
  effective_to: null, min_kra_score: null, requires_finalized_kra: true, activation_bonus: "5000.00", has_placeholder_values: true, notes: "",
  slabs: [], minimums: [], activation_problems: ["The plan's values are placeholders awaiting confirmation; an Admin must confirm or change them first."] };
const STATEMENT: IncentiveStatement = { id: 6, employee: 5, employee_name: "Ravi RM", year: 2026, month: 12, plan: 2, plan_code: "RM_INCENTIVE",
  plan_version: 1, status: "CALCULATED", kra_score: "8.00", eligible: true, ineligible_reason: "", total_amount: "23000.00", lines: [],
  calculated_at: "2027-01-05T10:00:00Z", approved_at: null, hold_reason: "", version: 4, payment: null };

describe("Incentives (Admin configures)", () => {
  it("confirms placeholder values with a note and holds a statement with a reason", async () => {
    const posts: { path: string; body: unknown }[] = [];
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/incentives/plans/", () => HttpResponse.json([PLAN])),
      http.get("*/api/v1/incentives/statements/", () => HttpResponse.json(page([STATEMENT]))),
      http.post("*/api/v1/incentives/plans/2/confirm-values/", async ({ request }) => { posts.push({ path: "confirm", body: await request.json() }); return HttpResponse.json({ ...PLAN, has_placeholder_values: false }); }),
      http.post("*/api/v1/incentives/statements/6/hold/", async ({ request }) => { posts.push({ path: "hold", body: await request.json() }); return HttpResponse.json({ ...STATEMENT, status: "ON_HOLD" }); }));
    renderApp("/incentives");
    expect(await screen.findByText(/placeholders awaiting confirmation/)).toBeInTheDocument();
    const confirm = screen.getByRole("button", { name: "Confirm values" });
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Approved by/), "Policy v3 s9");
    await userEvent.click(confirm);
    await waitFor(() => expect(posts[0]).toEqual({ path: "confirm", body: { note: "Policy v3 s9" } }));
    const hold = screen.getByRole("button", { name: "Hold" });
    expect(hold).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Hold reason/), "Compliance check");
    await userEvent.click(hold);
    await waitFor(() => expect(posts[1]).toEqual({ path: "hold", body: { version: 4, reason: "Compliance check", release: false } }));
  });
});
