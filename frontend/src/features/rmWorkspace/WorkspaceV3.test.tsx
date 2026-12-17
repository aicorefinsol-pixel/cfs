/** RM Workspace v3 corrections: return navigation, grouped milestones, new journey states, one SLA countdown with the
 * deadline kept apart from the allowed duration, and follow-up "Load more". Every server response is mocked. */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import { BackToList } from "../leadHub/BackToList";
import { JourneyPanel } from "../leadHub/JourneyPanel";
import { safeReturnTo } from "../leadHub/returnTo";
import type { Journey, JourneyStep, SlaClock } from "../leadHub/leadHubApi";
import { server, signedInAs } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import type { WorkspaceFollowUp, WorkspaceFollowUps } from "./rmWorkspaceApi";

const emp = { id: 8, full_name: "Rhea RM" };
const dept = { code: "RM", name: "Relationship Management" };
const clock = (over: Partial<SlaClock> = {}): SlaClock => ({
  id: 9, stage: "RM_FIRST_CONTACT", label: "RM first contact", cycle: 1, started_at: "2026-12-09T05:00:00Z", due_at: "2026-12-09T07:00:00Z",
  completed_at: null, clock: "WORKING", hours: 2, working_days: null, state: "RUNNING", seconds_remaining: 3600, overdue_seconds: 0,
  server_now: "2026-12-09T06:00:00Z", employee: emp, responsible: emp, completed_by: null, overdue_flagged_at: null, reason: null, reason_required: false, ...over });
const step = (o: Partial<JourneyStep> & { key: string; title: string }): JourneyStep => ({ instruction: "", action: null, department: dept, state: "locked",
  responsible: null, queue: false, sla_stage: null, sla_defined: false, sla: null, level: null, can_act: false, ...o });
const journey = (steps: JourneyStep[], current: string | null, over: Partial<Journey> = {}): Journey => ({
  kind: "standard", stage: { code: "X", label: "Contacted" }, steps, current, next: null, finished: false, closed: false, ...over });

describe("safeReturnTo accepts only the two in-app lead areas", () => {
  it.each([
    ["/rm-workspace", true], ["/rm-workspace?tab=business&view=sent&product=SIP", true], ["/business-leads", true], ["/business-leads?view=sent", true],
    ["https://evil.example/rm-workspace", false], ["//evil.example", false], ["/rm-workspace/../admin", false], ["/admin", false], ["/my-leads/3", false],
    ["rm-workspace", false], ["/rm-workspace\\evil", false], ["/business-leads/5", false], ["/rm-workspace?x=http://evil", false], ["", false], [null, false], [7, false],
  ])("%j -> %s", (value, ok) => {
    expect(safeReturnTo(value)).toBe(ok ? value : null);
  });
});

describe("safeReturnTo for DM Assigned lead pages", () => {
  it.each([
    ["/rm-workspace?tab=dm", true], ["/my-leads", true], ["/my-leads/", true], ["/business-leads", false], ["/my-leads/7", false], ["//evil.example", false],
    ["https://evil.example/my-leads", false], ["/admin", false], ["javascript:alert(1)", false], [{ a: 1 }, false],
  ])("%j -> %s", (value, ok) => {
    expect(safeReturnTo(value, "dm")).toBe(ok ? value : null);
  });
  it("a DM page does not accept /business-leads and a Business page does not accept /my-leads", () => {
    expect(safeReturnTo("/my-leads", "business")).toBeNull();
    expect(safeReturnTo("/business-leads", "dm")).toBeNull();
  });
});

describe("BackToList", () => {
  const at = (state: unknown) => render(<MemoryRouter initialEntries={[{ pathname: "/business-leads/5", state }]}><BackToList /></MemoryRouter>);
  it("defaults to the Business leads list", () => {
    at(undefined);
    expect(screen.getByRole("link", { name: "← CFS Leads" })).toHaveAttribute("href", "/business-leads");
  });
  it("returns to the RM Workspace address it was given", () => {
    at({ returnTo: "/rm-workspace?tab=business&view=sent&product=SIP&status=IN_PROGRESS&stage=rm_contact" });
    expect(screen.getByRole("link", { name: "← RM Workspace" })).toHaveAttribute("href", "/rm-workspace?tab=business&view=sent&product=SIP&status=IN_PROGRESS&stage=rm_contact");
  });
  it.each(["https://evil.example", "//evil.example", "/admin", 42])("ignores an unsafe target %j", (bad) => {
    at({ returnTo: bad });
    expect(screen.getByRole("link", { name: "← CFS Leads" })).toHaveAttribute("href", "/business-leads");
  });
});

// --- a full lead mock serving BOTH detail pages (workflow tab and work tab) ----------------------------------------------------

const ROW = { id: 5, lead_no: "LD-000005", name: "Meera Shah", product: "SIP", workflow: "RM_FIRST", stage: "ASSIGNED", stage_label: "Assigned", status: "ASSIGNED",
  source_employee: emp, assigned_rm: emp, processing_employee: null, parent_lead_no: null, expected_value: null, current_clock: null, overdue: false,
  created_at: "2026-12-09T05:00:00Z", actual_amount: null, converted: false, payment_status: null, existing_client_id: null, origin: "LEADS" };
const ABIL = { can_work: true, can_assign: true, can_claim: false, can_select_rm: false, can_submit_evidence: true, can_reopen: false, can_reverse: false, can_manage_followups: true, read_only: false };
function serveLead(role: "Relationship Manager" | "Digital Marketing Executive" = "Relationship Manager") {
  server.use(
    signedInAs(role),
    http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json({ as_of: "2026-12-09T10:00:00Z", counts: { overdue: 0, today: 0, upcoming: 0 }, overdue: [], today: [], upcoming: [] })),
    http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
    http.get("*/api/v1/lead-management/", () => HttpResponse.json({ results: [ROW] })),
    http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json([])),
    http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])),
    http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({
      id: 5, version: 4, business_transactions: [], insurance_record: null, credit: null,
      info: { name: "Meera Shah", mobile: "9876543210", product: "SIP", product_label: "SIP", source_employee: emp, processing_department: { code: "OPS", name: "Operations" },
        processing_employee: emp, client_owner: null, expected_value: null, details: "", stage: "ASSIGNED", stage_label: "Assigned", status: "ASSIGNED", status_label: "Assigned",
        close_reason: "", created_at: "2026-12-01T05:00:00Z", last_activity: null, lead_no: "LD-000005" },
      flow: [{ code: "CONTACTED", label: "Contacted", kind: "manual" }, { code: "EVIDENCE_SUBMITTED", label: "Evidence", kind: "system" }],
      stage_options: [], abilities: ABIL, contacts: [], followups: [], assignments: [], documents: [], evidence: [], client: null,
      assignable_employees: [], relationship_managers: [],
      lead: { lead_no: "LD-000005", workflow: "RM_FIRST", origin: "LEADS", assigned_rm: emp, existing_client: null, parent: null, requests: [], slas: [clock()], abilities: {},
        work_credits: [], role_of_viewer: "rm",
        journey: journey([step({ key: "contact", title: "Contact the client", instruction: "Call the client.", state: "current", action: "log_call", can_act: true, responsible: emp,
          sla_defined: true, sla: clock(), level: "ON_TRACK", sla_stage: "RM_FIRST_CONTACT" })], "contact", { kind: "rm_first" }) },
    })),
  );
}
const WS = "/rm-workspace?tab=business&view=sent&product=SIP&status=IN_PROGRESS&stage=rm_contact";

describe("Back from a Business lead", () => {
  beforeEach(() => { sessionStorage.clear(); });

  it("opened from the RM Workspace, Back restores the tab, Business sub-tab, product, status and stage", async () => {
    serveLead();
    renderApp(WS);
    await userEvent.click(await screen.findByRole("link", { name: "Open" }));
    const back = await screen.findByRole("link", { name: "← RM Workspace" });
    expect(back).toHaveAttribute("href", WS);
    await userEvent.click(back);
    expect(await screen.findByRole("tab", { name: "CFS Leads", selected: true })).toBeInTheDocument();
    expect(await screen.findByRole("tab", { name: "Sent by me", selected: true })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Product" })).toHaveTextContent("SIP");
    expect(screen.getByRole("combobox", { name: "Status" })).toHaveTextContent("IN PROGRESS");
    expect(screen.getByLabelText("Stage code")).toHaveValue("rm_contact");
  });

  it("keeps the same target when moving between the workflow page and the work page, and through the journey button", async () => {
    serveLead();
    renderApp(WS);
    await userEvent.click(await screen.findByRole("link", { name: "Open" }));
    expect(await screen.findByRole("link", { name: "← RM Workspace" })).toHaveAttribute("href", WS);
    await userEvent.click(await screen.findByRole("link", { name: "Go to the form" })); // journey button -> the work page
    await screen.findByRole("button", { name: "Log call" });
    expect(screen.getByRole("link", { name: "← RM Workspace" })).toHaveAttribute("href", WS);
    await userEvent.click(screen.getByRole("tab", { name: "Workflow and timeline" })); // and back to the workflow page
    expect(await screen.findByRole("link", { name: "← RM Workspace" })).toHaveAttribute("href", WS);
    await userEvent.click(screen.getByRole("tab", { name: "Calls, follow-ups and documents" }));
    await screen.findByRole("button", { name: "Log call" });
    await userEvent.click(screen.getByRole("link", { name: "← RM Workspace" }));
    expect(await screen.findByRole("tab", { name: "Sent by me", selected: true })).toBeInTheDocument();
  });

  it("a user on /business-leads still returns to /business-leads", async () => {
    serveLead("Digital Marketing Executive");
    renderApp("/business-leads");
    await userEvent.click(await screen.findByRole("link", { name: "Open" }));
    const back = await screen.findByRole("link", { name: "← CFS Leads" });
    expect(back).toHaveAttribute("href", "/business-leads");
    expect(screen.queryByRole("link", { name: "← RM Workspace" })).not.toBeInTheDocument();
    await userEvent.click(back);
    expect(await screen.findByRole("table", { name: "CFS Leads" })).toBeInTheDocument();
  });

  it("a lead opened by address (no state) returns to /business-leads", async () => {
    serveLead();
    renderApp("/business-leads/5/work");
    expect(await screen.findByRole("link", { name: "← CFS Leads" })).toHaveAttribute("href", "/business-leads");
  });

  it("a follow-up opened from the RM Workspace returns to the follow-ups page it came from", async () => {
    serveLead();
    server.use(http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json({
      as_of: "2026-12-09T10:00:00Z", counts: { overdue: 0, today: 1, upcoming: 0 }, overdue: [], upcoming: [],
      today: [{ lead_type: "BUSINESS", lead_id: 5, ref: "LD-000005", name: "Meera Shah", phone: "", city: "", product: "SIP", due_at: "2026-12-09T12:00:00Z", call_id: null, followup_id: 12, note: "x", outcome: null }] })));
    renderApp("/rm-workspace?tab=business&view=received");
    await userEvent.click(await screen.findByRole("link", { name: "Open LD-000005" }));
    expect(await screen.findByRole("link", { name: "← RM Workspace" })).toHaveAttribute("href", "/rm-workspace?tab=business&view=received");
  });
});

// --- grouped milestones -----------------------------------------------------------------------------------------------------------

describe("Grouped milestones in the journey", () => {
  const G = { contact: { key: "contact", label: "Contact" }, documents: { key: "documents", label: "Documents" } };
  const steps = () => [
    step({ key: "stage_ASSIGNED", title: "Assigned", state: "done" }),
    step({ key: "stage_CONTACT_PENDING", title: "Contact Pending", state: "done", group: G.contact }),
    step({ key: "stage_CONTACTED", title: "Contacted", state: "current", group: G.contact, action: "stage", can_act: true, responsible: emp, instruction: "Move the lead to Contacted." }),
    step({ key: "stage_INTERESTED", title: "Interested" }),
    step({ key: "stage_DOCS_PENDING", title: "Documents Pending", group: G.documents }),
    step({ key: "stage_DOCS_RECEIVED", title: "Documents Received", group: G.documents }),
  ];

  it("shows Contact and Documents as milestones with the real sub-status inside", () => {
    renderWithProviders(<JourneyPanel journey={journey(steps(), "stage_CONTACTED")} leadId={5} />, "/business-leads/5");
    const contact = screen.getByRole("listitem", { name: "Contact milestone" });
    expect(within(contact).getAllByText("Now")).toHaveLength(2); // the milestone and its current sub-step
    const subs = within(within(contact).getByRole("list", { name: "Contact steps" })).getAllByRole("listitem");
    expect(subs.map((s) => s.textContent)).toEqual([expect.stringContaining("Contact Pending"), expect.stringContaining("Contacted")]);
    expect(within(subs[0]).getByText("Done")).toBeInTheDocument(); // the pending sub-status is visible, not hidden by the group
    expect(within(subs[1]).getByText("Now")).toBeInTheDocument();
    const docs = screen.getByRole("listitem", { name: "Documents milestone" });
    expect(within(docs).getAllByText("Locked").length).toBeGreaterThanOrEqual(1);
    expect(within(within(docs).getByRole("list", { name: "Documents steps" })).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("listitem", { name: "Contact milestone" }).closest("ol")).toBe(screen.getByRole("list", { name: "Journey steps" }));
  });

  it("keeps the underlying action: the button still opens the same form and the current step is the real one", () => {
    renderWithProviders(<JourneyPanel journey={journey(steps(), "stage_CONTACTED")} leadId={5} />, "/business-leads/5");
    const cur = screen.getByLabelText("Current action");
    expect(within(cur).getByRole("heading", { name: "Contacted" })).toBeInTheDocument(); // not "Contact"
    expect(within(cur).getByRole("link", { name: "Go to the form" })).toHaveAttribute("href", "/business-leads/5/work#stage-form");
  });

  it("a milestone is Done only when every sub-status is done, and In progress when only some are", () => {
    const done = steps().map((s) => (s.group?.key === "contact" ? { ...s, state: "done" as const } : s));
    renderWithProviders(<JourneyPanel journey={journey(done, "stage_INTERESTED")} leadId={5} />, "/business-leads/5");
    expect(within(screen.getByRole("listitem", { name: "Contact milestone" })).getAllByText("Done").length).toBe(3); // milestone + 2 sub-steps
    const partial = steps().map((s) => (s.key === "stage_CONTACTED" ? { ...s, state: "locked" as const, can_act: false } : s));
    renderWithProviders(<JourneyPanel journey={journey(partial, null)} leadId={5} />, "/business-leads/5");
    expect(screen.getAllByText("In progress").length).toBe(1);
  });

  it("leaves a journey without groups as a flat list", () => {
    renderWithProviders(<JourneyPanel journey={journey([step({ key: "a", title: "A", state: "current" }), step({ key: "b", title: "B" })], "a")} leadId={5} />, "/business-leads/5");
    expect(screen.queryByRole("listitem", { name: /milestone/ })).not.toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Journey steps" })).getAllByRole("listitem")).toHaveLength(2);
  });
});

describe("Journey states from the server", () => {
  it("labels waiting, available, not applicable, only-if-needed and skipped steps and offers no action on the conditional ones", () => {
    const s = [
      step({ key: "p1", title: "SIP", state: "waiting", action: "rm_respond_SIP", can_act: true, instruction: "Client asked for a call back." }),
      step({ key: "p2", title: "Lumpsum", state: "available", action: "rm_propose", can_act: true }),
      step({ key: "p3", title: "Inform the RM", state: "not_applicable" }),
      step({ key: "p4", title: "RM collects documents", state: "not_triggered" }),
      step({ key: "p5", title: "Old step", state: "skipped" }),
    ];
    renderWithProviders(<JourneyPanel journey={journey(s, null)} leadId={5} />, "/business-leads/5");
    const list = screen.getByRole("list", { name: "Journey steps" });
    for (const t of ["Waiting", "Available", "Not applicable", "Only if needed", "Skipped"]) expect(within(list).getByText(t)).toBeInTheDocument();
    const waiting = screen.getByLabelText("Waiting step"); // nothing is "current" but the call back is explained and still reachable
    expect(waiting).toHaveTextContent("Client asked for a call back.");
    expect(within(waiting).getByRole("link", { name: "Go to the form" })).toHaveAttribute("href", "/business-leads/5#action-rm-respond-SIP");
    expect(screen.queryByText("Nothing is waiting on you here right now.")).not.toBeInTheDocument();
  });
});

// --- one countdown; deadline versus allowed duration ----------------------------------------------------------------------------------

describe("SLA display", () => {
  const cur = (sla: SlaClock) => journey([step({ key: "c", title: "Contact", state: "current", sla, sla_defined: true, level: "ON_TRACK", responsible: emp, action: "log_call", can_act: true })], "c");

  it("shows the remaining time once, the deadline as a date, and the allowed working-hours duration separately", () => {
    renderWithProviders(<JourneyPanel journey={cur(clock())} leadId={5} />, "/business-leads/5");
    const box = screen.getByLabelText("Current action");
    expect(within(box).getAllByText(/left/)).toHaveLength(1); // the chip only
    expect(within(box).getByLabelText("SLA deadline")).toHaveTextContent(/Deadline:/);
    const allowed = within(box).getByLabelText("SLA allowed duration");
    expect(allowed).toHaveTextContent("Allowed duration: 2 working hours (the clock pauses outside working time).");
    expect(allowed).toHaveTextContent(/calendar time until the deadline, not working hours remaining/);
    expect(box).not.toHaveTextContent(/Allowed time/);
  });

  it("does not add the working-time note to a clock-hour (wall) clock, and words a working-day clock in days", () => {
    renderWithProviders(<JourneyPanel journey={cur(clock({ clock: "WALL", hours: 4 }))} leadId={5} />, "/business-leads/5");
    const a = screen.getByLabelText("SLA allowed duration");
    expect(a).toHaveTextContent("Allowed duration: 4 clock hours.");
    expect(a).not.toHaveTextContent(/not working hours/);
  });

  it("words working-day and same-day clocks as durations", () => {
    const { unmount } = renderWithProviders(<JourneyPanel journey={cur(clock({ clock: "WORKDAYS", hours: null, working_days: 2 }))} leadId={5} />, "/business-leads/5");
    expect(screen.getByLabelText("SLA allowed duration")).toHaveTextContent("Allowed duration: 2 working days.");
    unmount();
    renderWithProviders(<JourneyPanel journey={cur(clock({ clock: "SAMEDAY", hours: null }))} leadId={5} />, "/business-leads/5");
    expect(screen.getByLabelText("SLA allowed duration")).toHaveTextContent(/same working day/);
  });
});

// --- follow-up "Load more" ------------------------------------------------------------------------------------------------------------------

describe("Follow-ups: more rows than are shown", () => {
  const fu = (n: number, type: WorkspaceFollowUp["lead_type"] = "BUSINESS"): WorkspaceFollowUp => ({ lead_type: type, lead_id: 100 + n, ref: `LD-${n}`, name: `Client ${n}`, phone: "", city: "", product: "SIP",
    due_at: `2026-12-08T0${n}:00:00Z`, call_id: type === "DM_ASSIGNED" ? n : null, followup_id: type === "BUSINESS" ? n : null, note: `note ${n}`, outcome: null });
  const first: WorkspaceFollowUps = { as_of: "2026-12-09T10:00:00Z", counts: { overdue: 5, today: 0, upcoming: 0 }, overdue: [fu(1), fu(2)], today: [], upcoming: [] };

  function serveBucket(seen: URL[], more: Partial<WorkspaceFollowUps> & { as_of?: string }) {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/rm-workspace/follow-ups/", ({ request }) => {
        const u = new URL(request.url); seen.push(u);
        return HttpResponse.json(u.searchParams.get("section") ? { ...first, overdue: [fu(3), fu(4), fu(2)], ...more } : first); // fu(2) repeated on purpose
      }));
  }

  it("says how many are shown of how many exist, and Load more appends the next rows without duplicates", async () => {
    const seen: URL[] = [];
    serveBucket(seen, {});
    renderApp("/rm-workspace");
    const box = await screen.findByLabelText("Follow-ups dashboard");
    expect(await within(box).findByText("Overdue: 5")).toBeInTheDocument();
    expect(within(box).getByRole("status")).toHaveTextContent("Showing 2 of 5 overdue follow-ups");
    expect(within(box).getAllByRole("link", { name: /^Open LD-/ })).toHaveLength(2);
    await userEvent.click(within(box).getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(within(box).getAllByRole("link", { name: /^Open LD-/ })).toHaveLength(4)); // 2 + 2 new, the repeated row ignored
    const call = seen.find((u) => u.searchParams.get("section"));
    expect(call?.searchParams.get("section")).toBe("overdue");
    expect(call?.searchParams.get("offset")).toBe("2");
    expect(within(box).getByRole("status")).toHaveTextContent("Showing 4 of 5 overdue follow-ups"); // the count itself never changed
    expect(within(box).getByText("Overdue: 5")).toBeInTheDocument();
  });

  it("shows neither the notice nor the button when everything is already displayed", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json({ ...first, counts: { overdue: 2, today: 0, upcoming: 0 } })));
    renderApp("/rm-workspace");
    const box = await screen.findByLabelText("Follow-ups dashboard");
    await within(box).findByText("Overdue: 2");
    expect(within(box).queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    expect(within(box).queryByRole("status")).not.toBeInTheDocument();
  });

  it("reports a failed Load more and keeps the rows already shown", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/rm-workspace/follow-ups/", ({ request }) => (new URL(request.url).searchParams.get("section") ? new HttpResponse(null, { status: 500 }) : HttpResponse.json(first))));
    renderApp("/rm-workspace");
    const box = await screen.findByLabelText("Follow-ups dashboard");
    await userEvent.click(await within(box).findByRole("button", { name: "Load more" }));
    expect(await within(box).findByText(/Could not load more/)).toBeInTheDocument();
    expect(within(box).getAllByRole("link", { name: /^Open LD-/ })).toHaveLength(2);
  });
});


// --- V4: DM Assigned lead return navigation ----------------------------------------------------------------------------------------

const MY = { id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur", product_interest: "", stage: "ASSIGNED",
  assigned_at: "2026-12-09T05:00:00Z", call_history: [], next_followup_at: null };
const DM_FU: WorkspaceFollowUps = { as_of: "2026-12-09T10:00:00Z", counts: { overdue: 1, today: 0, upcoming: 0 },
  overdue: [{ lead_type: "DM_ASSIGNED", lead_id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", city: "Jaipur", product: null,
    due_at: "2026-12-09T08:00:00Z", call_id: 31, followup_id: null, note: "", outcome: "BUSY_CALL_BACK" }], today: [], upcoming: [] };
function serveDm() {
  server.use(signedInAs("Relationship Manager"),
    http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json(DM_FU)),
    http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 1, next: null, previous: null, results: [MY] })),
    http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MY)),
    http.get("*/api/v1/my-leads/follow-ups/", () => HttpResponse.json({ as_of: DM_FU.as_of, counts: { overdue: 0, today: 0, upcoming: 0 }, overdue: [], today: [], upcoming: [] })),
    http.get("*/api/v1/lead-management/", () => HttpResponse.json({ results: [] })),
    http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json([])));
}

describe("Back from a DM Assigned lead", () => {
  beforeEach(() => { sessionStorage.clear(); });

  it("a DM follow-up opened from the RM Workspace returns to the exact workspace address", async () => {
    serveDm();
    renderApp("/rm-workspace?tab=dm");
    await userEvent.click(await screen.findByRole("link", { name: "Open L-000007" }));
    const back = await screen.findByRole("link", { name: "← RM Workspace" });
    expect(back).toHaveAttribute("href", "/rm-workspace?tab=dm");
    await userEvent.click(back);
    expect(await screen.findByRole("tab", { name: "DM Assigned Leads", selected: true })).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "My leads" })).toBeInTheDocument();
  });

  it("a DM lead opened from the DM Assigned tab returns to the same tab", async () => {
    serveDm();
    renderApp("/rm-workspace?tab=dm");
    const table = await screen.findByRole("table", { name: "My leads" });
    await userEvent.click(await within(table).findByRole("button", { name: "Open" }));
    expect(await screen.findByRole("heading", { name: /L-000007/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "← RM Workspace" }));
    expect(await screen.findByRole("tab", { name: "DM Assigned Leads", selected: true })).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "My leads" })).toBeInTheDocument();
  });

  it("a lead opened from standalone My leads returns to /my-leads", async () => {
    serveDm();
    renderApp("/my-leads");
    const table = await screen.findByRole("table", { name: "My leads" });
    await userEvent.click(await within(table).findByRole("button", { name: "Open" }));
    const back = await screen.findByRole("link", { name: "← My leads" });
    expect(back).toHaveAttribute("href", "/my-leads");
    expect(screen.queryByRole("link", { name: "← RM Workspace" })).not.toBeInTheDocument();
    await userEvent.click(back);
    expect(await screen.findByRole("table", { name: "My leads" })).toBeInTheDocument();
  });

  it("an address opened directly has the standalone Back, and unsafe state is ignored", async () => {
    serveDm();
    const { unmount } = renderApp("/my-leads/7");
    expect(await screen.findByRole("link", { name: "← My leads" })).toHaveAttribute("href", "/my-leads");
    unmount();
    for (const bad of ["https://evil.example", "//evil.example", "/admin", "/business-leads", 5, null]) {
      const r = render(<MemoryRouter initialEntries={[{ pathname: "/my-leads/7", state: { returnTo: bad } }]}><BackToList kind="dm" /></MemoryRouter>);
      expect(screen.getByRole("link", { name: "← My leads" })).toHaveAttribute("href", "/my-leads");
      r.unmount();
    }
  });
});

describe("Back from a Business lead is unchanged by the DM change", () => {
  it("the Business tab Open still returns to the Business tab with its filters", async () => {
    serveLead();
    renderApp(WS);
    await userEvent.click(await screen.findByRole("link", { name: "Open" }));
    expect(await screen.findByRole("link", { name: "← RM Workspace" })).toHaveAttribute("href", WS);
    expect(screen.queryByRole("link", { name: "← My leads" })).not.toBeInTheDocument();
  });
});

// --- V4: one response form per proposal --------------------------------------------------------------------------------------------

type Prop = { id: number; product: "SIP" | "LUMPSUM"; response: string };
const proposal = (p: Prop) => ({ id: p.id, product: p.product, response: p.response, proposed_at: "2026-12-09T05:00:00Z", proposed_by: "Rhea", notes: "",
  responded_at: p.response === "PENDING" ? null : "2026-12-09T06:00:00Z", interest_level: "", objection: "", next_followup_at: null, expected_amount: null,
  request: p.response === "INTERESTED" ? { id: 99, lead_no: "LD-000099", status: "ASSIGNED", stage: "ASSIGNED" } : null });
function serveRmFirst(props: Prop[]) {
  const by = Object.fromEntries(props.map((p) => [p.product, p]));
  const mk = (prod: "SIP" | "LUMPSUM") => {
    const p = by[prod];
    if (!p) return step({ key: `product_${prod}`, title: `Propose ${prod}`, state: "available", action: "rm_propose", can_act: true });
    if (p.response === "PENDING") return step({ key: `product_${prod}`, title: `${prod}: record the client's response`, state: "current", action: `rm_respond_${prod}`, can_act: true, responsible: emp });
    if (p.response === "CALLBACK") return step({ key: `product_${prod}`, title: `${prod}: client asked for a call back`, state: "waiting", action: `rm_respond_${prod}`, can_act: true, responsible: emp });
    return step({ key: `product_${prod}`, title: `${prod}: client interested`, state: "done" });
  };
  const steps = [mk("SIP"), mk("LUMPSUM")];
  const current = steps.find((x) => x.state === "current")?.key ?? null;
  server.use(signedInAs("Relationship Manager"),
    http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])),
    http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json({
      id: 5, version: 4, business_transactions: [], insurance_record: null, credit: null,
      info: { stage: "ASSIGNED", status: "ASSIGNED", name: "Meera Shah" },
      lead: { lead_no: "LD-000005", workflow: "RM_FIRST", origin: "LEADS", assigned_rm: emp, existing_client: null, parent: null, requests: [], slas: [],
        abilities: { can_propose: true, can_respond: true }, work_credits: [], role_of_viewer: "rm", proposals: props.map(proposal),
        journey: journey(steps, current, { kind: "rm_first" }) } })));
}
const formFor = (product: string) => screen.queryByRole("form", { name: `Record client response (${product})` });

describe("RM-first: each proposal awaiting a response has its own form and its own journey target", () => {
  it.each([
    ["SIP proposed before Lumpsum", [{ id: 11, product: "SIP", response: "PENDING" }, { id: 12, product: "LUMPSUM", response: "PENDING" }]],
    ["Lumpsum proposed before SIP", [{ id: 11, product: "LUMPSUM", response: "PENDING" }, { id: 12, product: "SIP", response: "PENDING" }]],
  ] as [string, Prop[]][])("both PENDING (%s): two forms, each journey button opens the form of its own product", async (_n, props) => {
    serveRmFirst(props);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Record client response (SIP)" });
    expect(formFor("LUMPSUM")).not.toBeNull();
    expect(formFor("SIP")).toHaveAttribute("id", "action-rm-respond-SIP");
    expect(formFor("LUMPSUM")).toHaveAttribute("id", "action-rm-respond-LUMPSUM");
    // the highlighted action is SIP (the journey's own order) and goes to the SIP form, whatever the order the proposals were created in
    const cur = screen.getByLabelText("Current action");
    expect(within(cur).getByRole("link", { name: "Go to the form" })).toHaveAttribute("href", "/business-leads/5#action-rm-respond-SIP");
    // the other product has its own button
    expect(screen.getByRole("link", { name: "Open the form for LUMPSUM: record the client's response" })).toHaveAttribute("href", "/business-leads/5#action-rm-respond-LUMPSUM");
    for (const prod of ["SIP", "LUMPSUM"]) {
      const target = document.getElementById(`action-rm-respond-${prod}`);
      expect(target?.tagName).toBe("FORM");
      expect(target?.getAttribute("aria-label")).toBe(`Record client response (${prod})`);
    }
  });

  it("each form answers its own proposal (the API path carries that proposal's id)", async () => {
    serveRmFirst([{ id: 11, product: "LUMPSUM", response: "PENDING" }, { id: 12, product: "SIP", response: "PENDING" }]);
    const hit: string[] = [];
    server.use(http.post("*/api/v1/lead-management/5/proposals/:id/response/", ({ params }) => { hit.push(String(params.id)); return HttpResponse.json({}); }));
    renderApp("/business-leads/5");
    const sip = await screen.findByRole("form", { name: "Record client response (SIP)" });
    await userEvent.click(within(sip).getByRole("combobox", { name: /Response/ }));
    await userEvent.click(await screen.findByRole("option", { name: "INTERESTED" }));
    await userEvent.click(within(sip).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(hit).toEqual(["12"])); // SIP is proposal 12 here, not the first one in the list
  });

  it("SIP CALLBACK and Lumpsum PENDING: the callback keeps a form and both buttons reach the right product", async () => {
    serveRmFirst([{ id: 11, product: "SIP", response: "CALLBACK" }, { id: 12, product: "LUMPSUM", response: "PENDING" }]);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Record client response (SIP)" });
    expect(formFor("LUMPSUM")).not.toBeNull();
    expect(within(screen.getByLabelText("Current action")).getByRole("link", { name: "Go to the form" })).toHaveAttribute("href", "/business-leads/5#action-rm-respond-LUMPSUM");
    expect(screen.getByRole("link", { name: "Open the form for SIP: client asked for a call back" })).toHaveAttribute("href", "/business-leads/5#action-rm-respond-SIP");
    expect(document.getElementById("action-rm-respond-SIP")?.tagName).toBe("FORM");
  });

  it("SIP INTERESTED and Lumpsum awaiting: only the unanswered product has a response form", async () => {
    serveRmFirst([{ id: 11, product: "SIP", response: "INTERESTED" }, { id: 12, product: "LUMPSUM", response: "PENDING" }]);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Record client response (LUMPSUM)" });
    expect(formFor("SIP")).toBeNull();
    expect(document.getElementById("action-rm-respond-SIP")).toBeNull();
    expect(within(screen.getByLabelText("Current action")).getByRole("link", { name: "Go to the form" })).toHaveAttribute("href", "/business-leads/5#action-rm-respond-LUMPSUM");
    expect(screen.queryByRole("link", { name: /Open the form for SIP/ })).not.toBeInTheDocument();
  });

  it("answered proposals get no form at all, and an unproposed product is still offered through the one propose form", async () => {
    serveRmFirst([{ id: 11, product: "SIP", response: "NOT_INTERESTED" }]);
    renderApp("/business-leads/5");
    await screen.findByRole("form", { name: "Propose a product" });
    expect(formFor("SIP")).toBeNull();
    expect(screen.queryByRole("form", { name: /Record client response/ })).not.toBeInTheDocument();
  });
});

// --- V4: Load more uses the first request's snapshot ---------------------------------------------------------------------------------------

describe("Follow-ups: Load more sends the snapshot it was given", () => {
  const one = (n: number): WorkspaceFollowUp => ({ lead_type: "BUSINESS", lead_id: 100 + n, ref: `LD-${n}`, name: `Client ${n}`, phone: "", city: "", product: "SIP",
    due_at: `2026-12-08T0${n}:00:00Z`, call_id: null, followup_id: n, note: `n${n}`, outcome: null });
  const SNAP = "2026-12-09T15:30:00.123456+05:30";
  const first: WorkspaceFollowUps = { as_of: SNAP, counts: { overdue: 4, today: 0, upcoming: 0 }, overdue: [one(1), one(2)], today: [], upcoming: [] };

  it("appends the next rows, sends as_of, and does NOT refetch the first page", async () => {
    const seen: URL[] = [];
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/rm-workspace/follow-ups/", ({ request }) => {
        const u = new URL(request.url); seen.push(u);
        // the real server answers a Load more at the snapshot it was given
        return HttpResponse.json(u.searchParams.get("section") ? { ...first, as_of: u.searchParams.get("as_of"), overdue: [one(3), one(4)] } : first);
      }));
    renderApp("/rm-workspace");
    const box = await screen.findByLabelText("Follow-ups dashboard");
    await userEvent.click(await within(box).findByRole("button", { name: "Load more" }));
    await waitFor(() => expect(within(box).getAllByRole("link", { name: /^Open LD-/ })).toHaveLength(4));
    const more = seen.filter((u) => u.searchParams.get("section"));
    expect(more).toHaveLength(1);
    expect(more[0].searchParams.get("as_of")).toBe(SNAP); // the exact timestamp of the first response
    expect(more[0].searchParams.get("offset")).toBe("2");
    expect(seen.filter((u) => !u.searchParams.get("section"))).toHaveLength(1); // the first page was not asked for again
    expect(within(box).queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    expect(within(box).getByText("Overdue: 4")).toBeInTheDocument();
  });

  it("when the server could not honour the snapshot (different as_of) it shows a fresh first page instead of mixing two", async () => {
    let firstCalls = 0;
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/rm-workspace/follow-ups/", ({ request }) => {
        if (new URL(request.url).searchParams.get("section")) return HttpResponse.json({ ...first, as_of: "2026-12-09T16:30:00+05:30", overdue: [one(3), one(4)] });
        firstCalls += 1;
        return HttpResponse.json(first);
      }));
    renderApp("/rm-workspace");
    const box = await screen.findByLabelText("Follow-ups dashboard");
    await userEvent.click(await within(box).findByRole("button", { name: "Load more" }));
    await waitFor(() => expect(firstCalls).toBe(2));
    expect(within(box).getAllByRole("link", { name: /^Open LD-/ })).toHaveLength(2); // the extra page was not appended to another snapshot
  });
});
