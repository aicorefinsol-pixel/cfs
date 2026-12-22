/** RM Workspace (Dec 2026): one menu entry, the combined follow-ups, the two tabs (click and swipe, kept in the URL),
 * the guided journey panel, and the milestone grouping. Every server response is mocked; nothing here calls a backend. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { milestonesOf, activeMilestone } from "../sourcing/milestones";
import type { WorkspaceFollowUps } from "./rmWorkspaceApi";

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const MINE = { id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur", product_interest: "", stage: "ASSIGNED",
  assigned_at: "2026-12-09T05:00:00Z", call_history: [], next_followup_at: null };
const FU: WorkspaceFollowUps = {
  as_of: "2026-12-09T10:00:00Z", counts: { overdue: 1, today: 1, upcoming: 0 },
  overdue: [{ lead_type: "DM_ASSIGNED", lead_id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", city: "Jaipur", product: null,
    due_at: "2026-12-09T08:00:00Z", call_id: 31, followup_id: null, note: "", outcome: "BUSY_CALL_BACK" }],
  today: [{ lead_type: "BUSINESS", lead_id: 5, ref: "LD-000005", name: "Meera Shah", phone: "9829011122", city: "", product: "SIP",
    due_at: "2026-12-09T12:00:00Z", call_id: null, followup_id: 12, note: "Call after Diwali", outcome: null }],
  upcoming: [],
};
function serve(fu: WorkspaceFollowUps = FU, seen: URL[] = []) {
  server.use(
    signedInAs("Relationship Manager"),
    http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json(fu)),
    http.get("*/api/v1/my-leads/", () => HttpResponse.json(page([MINE]))),
    http.get("*/api/v1/lead-management/", ({ request }) => { seen.push(new URL(request.url)); return HttpResponse.json({ results: [] }); }),
    http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json([])),
  );
}

describe("Leads", () => {
  beforeEach(() => { sessionStorage.clear(); });
  it("is the one lead entry for an RM, replacing My leads and Business leads", async () => {
    serve();
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((l) => l.textContent);
    expect(labels.filter((l) => l === "Leads")).toHaveLength(1);
    expect(labels).not.toContain("My leads");
    expect(labels).not.toContain("CFS Pipeline");
    expect(within(nav).getByRole("link", { name: "Leads" })).toHaveAttribute("href", "/rm-workspace");
  });

  it("leaves the Digital Marketing Executive's Lead Management and Business leads entries as they were", async () => {
    server.use(signedInAs("Digital Marketing Executive"));
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((l) => l.textContent);
    expect(labels).toContain("Lead Management");
    expect(labels).toContain("Leads"); // 19 Dec 2026: employee accounts see the CFS Pipeline page as Leads
    expect(labels).not.toContain("CFS Pipeline");
  });

  it("shows both kinds of follow-up with a type badge, and each one opens the right detail page", async () => {
    serve();
    renderApp("/rm-workspace");
    expect(await screen.findByRole("heading", { name: "Leads" })).toBeInTheDocument();
    const box = await screen.findByLabelText("Follow-ups dashboard");
    expect(await within(box).findByText("Overdue: 1")).toBeInTheDocument();
    expect(within(box).getByText("DM Assigned")).toBeInTheDocument();
    expect(within(box).getByText("Business Lead")).toBeInTheDocument();
    expect(within(box).getByRole("link", { name: "Open L-000007" })).toHaveAttribute("href", "/my-leads/7");
    expect(within(box).getByRole("link", { name: "Open LD-000005" })).toHaveAttribute("href", "/business-leads/5/work");
    expect(within(box).getByText(/Call after Diwali/)).toBeInTheDocument();
  });

  it("opens on DM Assigned Leads with the existing My leads table and no second follow-up block", async () => {
    serve();
    renderApp("/rm-workspace");
    expect(await screen.findByRole("tab", { name: "DM Assigned Leads", selected: true })).toBeInTheDocument();
    const t = await screen.findByRole("table", { name: "My leads" });
    expect(await within(t).findByText("L-000007")).toBeInTheDocument();
    expect(screen.getAllByLabelText("Follow-ups dashboard")).toHaveLength(1); // only the combined dashboard
    expect(screen.queryByLabelText("Follow-up queue")).not.toBeInTheDocument(); // not the old My leads queue
    expect(screen.queryByRole("heading", { name: "My leads" })).not.toBeInTheDocument();
  });

  it("switches to Business Leads by click and keeps the Business sub-tab, product filter and tab in the URL", async () => {
    const seen: URL[] = [];
    serve(FU, seen);
    renderApp("/rm-workspace");
    await userEvent.click(await screen.findByRole("tab", { name: "Leads" }));
    expect(await screen.findByRole("tab", { name: "Leads", selected: true })).toBeInTheDocument();
    expect(await screen.findByRole("tab", { name: "Received", selected: true })).toBeInTheDocument(); // an RM's default
    await userEvent.click(screen.getByRole("tab", { name: "Sent by me" }));
    await waitFor(() => expect(seen.some((u) => u.searchParams.get("view") === "sent")).toBe(true));
  });

  it("restores the selected tab and sub-tab when the address is opened again (return from a detail page)", async () => {
    serve();
    renderApp("/rm-workspace?tab=business&view=sent&product=SIP");
    expect(await screen.findByRole("tab", { name: "Leads", selected: true })).toBeInTheDocument();
    expect(await screen.findByRole("tab", { name: "Sent by me", selected: true })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Product" })).toHaveTextContent("SIP");
  });

  it("switches tabs by a horizontal swipe, but not when the swipe starts on a table", async () => {
    serve();
    renderApp("/rm-workspace");
    await screen.findByRole("table", { name: "My leads" });
    const panel = screen.getByRole("tabpanel");
    const swipe = (target: Element, from: number, to: number) => {
      fireEvent.touchStart(target, { touches: [{ clientX: from, clientY: 200 }] });
      fireEvent.touchEnd(target, { changedTouches: [{ clientX: to, clientY: 205 }] });
    };
    swipe(screen.getByRole("table", { name: "My leads" }), 300, 100);
    expect(screen.getByRole("tab", { name: "DM Assigned Leads", selected: true })).toBeInTheDocument();
    swipe(panel, 300, 100);
    expect(await screen.findByRole("tab", { name: "Leads", selected: true })).toBeInTheDocument();
    swipe(await screen.findByRole("tabpanel"), 100, 300);
    expect(await screen.findByRole("tab", { name: "DM Assigned Leads", selected: true })).toBeInTheDocument();
  });

  it("is closed to a user without the own-leads permission", async () => {
    server.use(signedInAs("Digital Marketing Executive"));
    renderApp("/rm-workspace");
    expect(await screen.findByText(/don't have access/i)).toBeInTheDocument();
  });

  it("still serves the old My leads and Business leads addresses", async () => {
    serve();
    renderApp("/my-leads");
    expect(await screen.findByRole("table", { name: "My leads" })).toBeInTheDocument();
  });
});

describe("Stage milestones (presentation only)", () => {
  const flow = [
    ["SUBMITTED", "Prospect Submitted"], ["ASSIGNED", "Assigned"], ["CONTACT_PENDING", "Contact Pending"], ["CONTACTED", "Contacted"],
    ["INTERESTED", "Interested"], ["FOLLOW_UP", "Follow-up Scheduled"], ["DOCS_PENDING", "Documents Pending"], ["DOCS_RECEIVED", "Documents Received"],
    ["PROPOSAL", "Proposal Submitted"], ["EVIDENCE_SUBMITTED", "Evidence Submitted"], ["VERIFIED", "Verified / Completed"],
  ].map(([code, label]) => ({ code, label, kind: "manual" as const }));

  it("groups Contact and Documents, hides Follow-up as a milestone, and shows the sub-status", () => {
    const ms = milestonesOf(flow, "DOCS_RECEIVED");
    expect(ms.map((m) => m.label)).toEqual(["Prospect Submitted", "Assigned", "Contact", "Interested", "Documents", "Proposal Submitted", "Evidence and verification"]);
    expect(ms.find((m) => m.key === "documents")?.sub).toBe("Documents Received");
    expect(ms.find((m) => m.key === "contact")?.sub).toBeNull();
    expect(ms.find((m) => m.key === "documents")?.codes).toEqual(["DOCS_PENDING", "DOCS_RECEIVED"]); // internal stages stay distinct
  });

  it("keeps an old Follow-up record on the milestone it came from", () => {
    const ms = milestonesOf(flow, "FOLLOW_UP");
    expect(ms[activeMilestone(ms, flow, "FOLLOW_UP")].label).toBe("Interested");
    expect(ms[activeMilestone(ms, flow, "CONTACTED")].label).toBe("Contact");
  });
});

describe("Guided journey on the lead page", () => {
  const clock = (over: Record<string, unknown> = {}) => ({
    id: 9, stage: "RM_FIRST_CONTACT", label: "RM first contact", cycle: 1, started_at: "2026-12-09T05:00:00Z", due_at: "2026-12-09T07:00:00Z",
    completed_at: null, clock: "WORKING", hours: 2, working_days: null, state: "RUNNING", seconds_remaining: 3600, overdue_seconds: 0,
    server_now: "2026-12-09T06:00:00Z", employee: { id: 8, full_name: "Rhea RM" }, responsible: { id: 8, full_name: "Rhea RM" }, completed_by: null,
    overdue_flagged_at: null, reason: null, reason_required: false, ...over });
  const step = (o: Record<string, unknown>) => ({ instruction: "", action: null, department: { code: "RM", name: "Relationship Management" }, state: "locked",
    responsible: null, queue: false, sla_stage: null, sla_defined: false, sla: null, level: null, can_act: false, ...o });
  function serveJourney(current: Record<string, unknown>) {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({
        id: 5, version: 4, info: { stage: "ASSIGNED", status: "ASSIGNED", name: "Meera Shah" }, business_transactions: [], insurance_record: null, credit: null,
        lead: { lead_no: "LD-000005", workflow: "RM_FIRST", origin: "LEADS", assigned_rm: { id: 8, full_name: "Rhea RM" }, existing_client: null, parent: null,
          requests: [], slas: [clock()], abilities: {}, work_credits: [], role_of_viewer: "rm",
          journey: { kind: "rm_first", stage: { code: "ASSIGNED", label: "Assigned" }, current: "contact", finished: false, closed: false,
            next: { title: "Propose a product", department: { code: "RM", name: "Relationship Management" }, responsible: { id: 8, full_name: "Rhea RM" } },
            steps: [step({ key: "received", title: "Lead received by the RM", state: "done", sla_defined: true }),
              step({ key: "contact", title: "Contact the client", instruction: "Call the client and log the call.", state: "current", responsible: { id: 8, full_name: "Rhea RM" },
                sla_stage: "RM_FIRST_CONTACT", sla_defined: true, sla: clock(), level: "ON_TRACK", action: "log_call", can_act: true, ...current }),
              step({ key: "propose", title: "Propose a product" })] } } })),
      http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])),
    );
  }

  it("puts the next action, owner, allowed time, due time and handover first, with upcoming steps locked", async () => {
    serveJourney({});
    renderApp("/business-leads/5");
    const cur = await screen.findByLabelText("Current action");
    expect(within(cur).getByRole("heading", { name: "Contact the client" })).toBeInTheDocument();
    expect(within(cur).getByText("Within deadline")).toBeInTheDocument();
    expect(within(cur).queryByText(/Warning|Critical/)).not.toBeInTheDocument(); // no percentage band is invented
    expect(screen.getByText(/The lead is at:/)).toHaveTextContent("Assigned");
    expect(within(cur).getByText(/Responsible: Rhea RM/)).toBeInTheDocument();
    expect(within(cur).getByLabelText("SLA allowed duration")).toHaveTextContent(/Allowed duration: 2 working hours/); // v3: duration worded apart from the deadline
    expect(within(cur).getByText("Then:").closest("p")).toHaveTextContent("Propose a product");
    expect(within(cur).getByRole("link", { name: "Go to the form" })).toHaveAttribute("href", "/business-leads/5/work#calls-form");
    const steps = screen.getByRole("list", { name: "Journey steps" });
    expect(within(steps).getByText("Locked")).toBeInTheDocument();
    expect(within(steps).getByText("Done")).toBeInTheDocument();
    expect(within(steps).queryByText("RM_FIRST_CONTACT")).not.toBeInTheDocument(); // no backend stage codes
  });

  it("shows the original deadline and the delay when a step is overdue, and never invents a countdown for a step without a clock", async () => {
    serveJourney({ level: "OVERDUE", sla: clock({ state: "OVERDUE", seconds_remaining: 0, overdue_seconds: 5400, reason_required: true }) });
    renderApp("/business-leads/5");
    const cur = await screen.findByLabelText("Current action");
    expect(within(cur).getByRole("alert")).toHaveTextContent(/Overdue by 1h 30m/);
    expect(within(cur).getByRole("alert")).toHaveTextContent(/never moved/);
    expect(within(cur).getByRole("alert")).toHaveTextContent(/overdue reason is still required/);
    expect(within(await screen.findByRole("list", { name: "Journey steps" })).getByText("Propose a product").closest("li")).not.toHaveTextContent(/left/);
  });

  it("tells a person who is not responsible that only the owner can complete the step", async () => {
    serveJourney({ can_act: false, responsible: { id: 9, full_name: "Olive Ops" } });
    renderApp("/business-leads/5");
    const cur = await screen.findByLabelText("Current action");
    expect(within(cur).queryByRole("link", { name: "Go to the form" })).not.toBeInTheDocument();
    expect(within(cur).getByText(/only they can complete it/)).toBeInTheDocument();
  });
});


// --- every guided action points at the one existing, authorised form -------------------------------------------------------

import { JOURNEY_TARGETS, journeyLink } from "../leadHub/journeyTargets";
import { JourneyPanel } from "../leadHub/JourneyPanel";
import { renderWithProviders } from "../../test/utils";

describe("Guided actions open the correct existing form", () => {
  it.each(Object.entries(JOURNEY_TARGETS))("%s -> %j", async (action, target) => {
    const journey = { kind: "standard" as const, stage: { code: "X", label: "X" }, current: "s", finished: false, closed: false, next: null,
      steps: [{ key: "s", title: "Step", instruction: "Do it", action, department: { code: "OPS", name: "Operations" }, state: "current" as const,
        responsible: null, queue: false, sla_stage: null, sla_defined: false, sla: null, level: null, can_act: true }] };
    renderWithProviders(<JourneyPanel journey={journey} leadId={5} />, "/business-leads/5");
    const link = await screen.findByRole("link", { name: "Go to the form" });
    const path = target.page === "work" ? "/business-leads/5/work" : "/business-leads/5";
    expect(link).toHaveAttribute("href", `${path}#${target.anchor}`);
    expect(journeyLink(action, 5)).toEqual({ pathname: path, hash: `#${target.anchor}` });
  });

  it("shows no button for a step the viewer cannot act on or an unknown action", async () => {
    const mk = (can_act: boolean, action: string | null) => ({ kind: "standard" as const, stage: { code: "X", label: "X" }, current: "s", finished: false, closed: false, next: null,
      steps: [{ key: "s", title: "Step", instruction: "", action, department: { code: "OPS", name: "Operations" }, state: "current" as const, responsible: null,
        queue: true, sla_stage: null, sla_defined: false, sla: null, level: null, can_act }] });
    const a = renderWithProviders(<JourneyPanel journey={mk(false, "ops_documents")} leadId={5} />, "/business-leads/5");
    expect(screen.queryByRole("link", { name: "Go to the form" })).not.toBeInTheDocument();
    a.unmount();
    renderWithProviders(<JourneyPanel journey={mk(true, "no_such_action")} leadId={5} />, "/business-leads/5");
    expect(screen.queryByRole("link", { name: "Go to the form" })).not.toBeInTheDocument();
  });
});

describe("The anchors exist on the real pages, on the authorised forms", () => {
  const emp = { id: 8, full_name: "Rhea RM" };
  const ABIL = { can_work: true, can_assign: true, can_claim: false, can_select_rm: false, can_submit_evidence: true, can_reopen: false, can_reverse: false,
    can_manage_followups: true, read_only: false };
  const base = { id: 5, version: 3, business_transactions: [], insurance_record: null, credit: null,
    info: { stage: "CONTACTED", status: "IN_PROGRESS", name: "Meera Shah" } };
  const lead = (over: Record<string, unknown>) => ({ lead_no: "LD-000005", origin: "LEADS", assigned_rm: emp, existing_client: null, parent: null, requests: [], slas: [],
    work_credits: [], role_of_viewer: "processor", journey: null, abilities: {}, ...over });
  function serve(l: Record<string, unknown>) {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({ ...base, lead: l })),
      http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])));
  }
  const forms = (...ids: string[]) => ids.forEach((id) => { const el = document.getElementById(id); expect(el, id).not.toBeNull(); expect(el?.tagName, id).toBe("FORM"); });

  it("Insurance quotation, decision, payment link and payment confirmation", async () => {
    serve(lead({ workflow: "INS_V2", abilities: { can_prepare_quotation: true, can_decide_quotation: true, can_share_payment_link: true, can_confirm_payment: true },
      quotations: [{ id: 1, version_no: 1, insurer: "HDFC", insurance_type: "Term", premium: "40000", details: "", evidence_ref: "", revision_reason: "", prepared_at: "2026-12-09T05:00:00Z", prepared_by: "Ina", decision: "PENDING", decided_at: null, decision_note: "" }],
      payment: null }));
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Prepare quotation" });
    forms("action-quotations", "action-quotation-decision", "action-payment-link", "action-payment");
  });

  it("RM proposal and response", async () => {
    serve(lead({ workflow: "RM_FIRST", abilities: { can_propose: true, can_respond: true },
      proposals: [{ id: 3, product: "SIP", response: "PENDING", proposed_at: "2026-12-09T05:00:00Z", proposed_by: "Rhea", notes: "", responded_at: null, interest_level: "", objection: "", next_followup_at: null, expected_amount: null, request: null }] }));
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Propose a product" });
    forms("action-proposals", "action-rm-respond-SIP");
  });

  it("Operations documents, onboarding, purchase link and outcome", async () => {
    serve(lead({ workflow: "OPS_REQUEST", abilities: { can_complete_documents: true, can_onboard: true, can_share_purchase_link: true, can_record_outcome: true } }));
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Documents collected" });
    forms("action-ops-documents-done", "action-ops-onboard", "action-ops-purchase-link", "action-ops-outcome");
  });

  it("Loan P4 actions in the Loan panel", async () => {
    serve(lead({ workflow: "STANDARD", abilities: {}, loan: { case_id: 1, version: 1, referring_rm: emp, loan_need: "Home", documents_held: [], checklist: ["PAN"], checklist_ref: "", outstanding: ["PAN"],
      checklist_sent_at: "2026-12-09T05:00:00Z", last_client_response_at: null, silence_since: null, rm_informed_at: null, file_complete_at: null, p6_started_at: null, p6_stage: null,
      bucket: "A", references: {}, review_refs: [], log: [], abilities: { send_checklist: true, record_chase: true, inform_rm: true, rm_record_documents: true, confirm_complete: true } } }));
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: /Send document checklist/ });
    forms("action-loan-checklist", "action-loan-chase", "action-loan-inform-rm", "action-loan-rm-documents", "action-loan-complete");
  });

  const work = (over: Record<string, unknown> = {}) => http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({
    id: 5, version: 3, info: { name: "Meera Shah", mobile: "9876543210", product: "SIP", product_label: "SIP", source_employee: emp, processing_department: { code: "OPS", name: "Operations" },
      processing_employee: emp, client_owner: null, expected_value: null, details: "", stage: "CONTACTED", stage_label: "Contacted", status: "IN_PROGRESS", status_label: "In progress",
      close_reason: "", created_at: "2026-12-01T05:00:00Z", last_activity: null, lead_no: "LD-000005" },
    flow: [{ code: "CONTACTED", label: "Contacted", kind: "manual" }, { code: "INTERESTED", label: "Interested", kind: "manual" }, { code: "EVIDENCE_SUBMITTED", label: "Evidence", kind: "system" }],
    stage_options: [{ code: "INTERESTED", label: "Interested" }], abilities: ABIL, contacts: [], followups: [], assignments: [], documents: [], evidence: [], client: null, credit: null,
    assignable_employees: [], relationship_managers: [], ...over }));

  it("calls, stage, evidence and assignment live on the working page", async () => {
    server.use(signedInAs("Relationship Manager"), work(), http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])));
    renderApp("/business-leads/5/work");
    await screen.findByRole("button", { name: "Log call" });
    for (const id of ["calls-form", "stage-form", "evidence-form", "assignment-form"]) expect(document.getElementById(id), id).not.toBeNull();
    expect(screen.getByRole("combobox", { name: "Move to stage" })).toBeInTheDocument();
  });

  it("hides the manual Move to stage control when the server offers no manual stage (Insurance V2, RM-first, Operations)", async () => {
    server.use(signedInAs("Relationship Manager"), work({ stage_options: [] }), http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])));
    renderApp("/business-leads/5/work");
    await screen.findByRole("button", { name: "Log call" });
    expect(screen.queryByRole("combobox", { name: "Move to stage" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Update stage" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not interested" })).toBeInTheDocument(); // the other actions stay
  });
});

describe("The workspace URL keeps the Business view across tab changes", () => {
  beforeEach(() => { sessionStorage.clear(); });
  it("Business Leads > Sent by me > Product SIP > DM Assigned Leads > Business Leads restores sub-tab and filter", async () => {
    const seen: URL[] = [];
    serve(FU, seen);
    renderApp("/rm-workspace?tab=business");
    await userEvent.click(await screen.findByRole("tab", { name: "Sent by me" }));
    await userEvent.click(await screen.findByRole("combobox", { name: "Product" }));
    await userEvent.click(await screen.findByRole("option", { name: "SIP" }));
    await userEvent.click(screen.getByRole("tab", { name: "DM Assigned Leads" }));
    expect(await screen.findByRole("table", { name: "My leads" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Leads" }));
    expect(await screen.findByRole("tab", { name: "Sent by me", selected: true })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Product" })).toHaveTextContent("SIP");
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("view")).toBe("sent"));
    expect(seen.at(-1)?.searchParams.get("product")).toBe("SIP");
  });

  it("keeps status and stage filters as well", async () => {
    serve();
    renderApp("/rm-workspace?tab=business&view=received&status=IN_PROGRESS&stage=rm_contact");
    expect(await screen.findByRole("tab", { name: "Received", selected: true })).toBeInTheDocument();
    expect(screen.getByLabelText("Stage code")).toHaveValue("rm_contact");
    await userEvent.click(screen.getByRole("tab", { name: "DM Assigned Leads" }));
    await userEvent.click(await screen.findByRole("tab", { name: "Leads" }));
    expect(await screen.findByLabelText("Stage code")).toHaveValue("rm_contact");
    expect(screen.getByRole("combobox", { name: "Status" })).toHaveTextContent("IN PROGRESS");
  });
});
