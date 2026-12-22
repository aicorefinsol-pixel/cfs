/** Dec 2026: separate lifecycles. Lead pipeline items end Convert / Not Interested (never Won / Lost);
 * client opportunities end Won / Lost; pending closure is its own place. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { PipelineDetail, PipelineList, PipelineScoring, PipelineRow, SourceAnalytics, SourceJourney } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const BASE = { lead_id: null, client_id: null, product: "", status: "OPEN", products: [], followup_source: "", overdue_seconds: 0, last_activity_at: null, rm_id: 1,
  opened_at: "2026-12-01T05:00:00Z", potential_value: null, bucket: "other" as const, followup_at: null };
const LEAD_ROW: PipelineRow = { ...BASE, id: 1, kind: "DM_LEAD", lifecycle: "ACTIVE", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], name: "Lead Lata", lead_id: 3 };
const CLIENT_ROW: PipelineRow = { ...BASE, id: 2, kind: "CLIENT", lifecycle: "ACTIVE", allowed_outcomes: ["WON", "LOST"], name: "Client Chetan", client_id: 4 };
const LIST: PipelineList = { as_of: "2026-12-14T05:00:00Z", counts: { overdue: 0, today: 0, upcoming: 0, other: 2 }, items: [LEAD_ROW, CLIENT_ROW],
  pending_closure: [{ id: 9, kind: "DM_LEAD", lifecycle: "NOT_INTERESTED_PENDING", name: "Pending Pooja", lead_id: 8, requested_at: "2026-12-13T05:00:00Z", reason: "Not needed now" }] };

describe("RM pipeline lifecycles", () => {
  it("keeps lead pipeline, client opportunities and pending closure apart", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/", () => HttpResponse.json(LIST)));
    renderApp("/crm/rm-pipeline");
    expect(await screen.findByText("Lead Lata")).toBeInTheDocument();
    expect(screen.queryByText("Client Chetan")).not.toBeInTheDocument();
    expect(screen.queryByText("Pending Pooja")).not.toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("Convert to client / Not Interested")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: /Client opportunities/ }));
    expect(await screen.findByText("Client Chetan")).toBeInTheDocument();
    expect(screen.getByText("Won / Lost")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: /Pending closure/ }));
    expect(await screen.findByText("Pending Pooja")).toBeInTheDocument();
    expect(screen.getByText(/never counted as stale/)).toBeInTheDocument();
  });

  it("a lead item offers Convert and Not Interested but never Won or Lost", async () => {
    const d: PipelineDetail = { id: 1, stage: "OPEN", lifecycle: "ACTIVE", kind: "DM_LEAD", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], origin: "DM_LEAD", lead_id: 3, client_id: null,
      name: "Lead Lata", interested_at: "2026-12-13T05:00:00Z", version: 1, followup_at: null, bucket: "other", last_activity_at: null, goal_planning: [], proposals: [], calls: [], events: [] };
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/1/", () => HttpResponse.json(d)));
    renderApp("/crm/rm-pipeline/1");
    expect(await screen.findByRole("button", { name: "Convert to client" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not Interested" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Won" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lost" })).not.toBeInTheDocument();
  });

  it("a client opportunity can be closed Won, and the version is sent", async () => {
    const d: PipelineDetail = { id: 2, stage: "OPEN", lifecycle: "ACTIVE", kind: "CLIENT", allowed_outcomes: ["WON", "LOST"], origin: "CLIENT", lead_id: null, client_id: 4,
      name: "Client Chetan", interested_at: null, version: 3, followup_at: null, bucket: "other", last_activity_at: null, goal_planning: [], proposals: [], calls: [], events: [] };
    let posted: unknown = null;
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/2/", () => HttpResponse.json(d)),
      http.post("*/api/v1/crm/pipeline/2/close/", async ({ request }) => { posted = await request.json(); return HttpResponse.json({ id: 2, stage: "WON" }); }));
    renderApp("/crm/rm-pipeline/2");
    expect(screen.queryByRole("button", { name: "Convert to client" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Won" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted).toMatchObject({ outcome: "WON", version: 3 });
  });

  it("shows Log a Call, Meeting Follow-up and Product proposals in that order, and no Financial Goal section", async () => {
    const d: PipelineDetail = { id: 1, stage: "OPEN", lifecycle: "ACTIVE", kind: "DM_LEAD", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], origin: "DM_LEAD", lead_id: 3, client_id: null,
      name: "Lead Lata", interested_at: null, version: 1, followup_at: null, bucket: "other", last_activity_at: null, proposals: [], calls: [], events: [], goal_planning: [], meetings: [] };
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/1/", () => HttpResponse.json(d)));
    renderApp("/crm/rm-pipeline/1");
    const log = await screen.findByRole("heading", { name: "Log a call" });
    const meeting = screen.getByRole("heading", { name: "Meeting Follow-up" });
    const proposals = screen.getByRole("heading", { name: "Product proposals" });
    expect(log.compareDocumentPosition(meeting) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(meeting.compareDocumentPosition(proposals) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText(/Finance goal|Financial goal/i)).toBeNull();
    expect(screen.queryByRole("button", { name: "Record Goal Planning" })).toBeNull();
  });

  it("shows the live KPI score and activity status, and states that proposals have no KPI", async () => {
    const d: PipelineDetail = { id: 1, stage: "OPEN", lifecycle: "ACTIVE", kind: "DM_LEAD", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], origin: "DM_LEAD", lead_id: 3, client_id: null,
      name: "Lead Lata", interested_at: null, version: 1, followup_at: null, bucket: "other", last_activity_at: null, proposals: [], calls: [], events: [], goal_planning: [], meetings: [] };
    const kpi = (code: string, label: string) => ({ metric_code: code, kpi: code.slice(3), label, weight: "0.60", unit: "COUNT", target: "20", actual: "5", achievement_pct: "25", score_pct: "0", points: "0.00", status: "SCORED", status_reason: "" });
    const scoring: PipelineScoring = { official: false, note: "Live preview, not official.", month: "2026-12", plan_resolved: true, plan: { name: "RM_KRA" },
      calls: { kpi: kpi("RM_R08", "R08 Outbound calls"), items: [{ id: 5, at: "2026-12-14T05:00:00Z", status: "COUNTED", reason: "Counts once towards Outbound calls (R08).", metric: "RM_R08" }] },
      meetings: { kpi: kpi("RM_R11", "R11 Meetings"), items: [{ id: 9, starts_at: "2026-12-15T05:00:00Z", status: "COMPLETED", score_status: "NO_KPI_RULE", reason: "No KPI rule scores a meeting with a lead." }] },
      proposals: { kpi: null, configured: false, reason: "No Product Proposal KPI exists in the RM plan; proposals earn no points.", items: [] } };
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/1/", () => HttpResponse.json(d)), http.get("*/api/v1/crm/pipeline/1/scoring/", () => HttpResponse.json(scoring)));
    renderApp("/crm/rm-pipeline/1");
    expect(await screen.findByRole("heading", { name: "Performance score" })).toBeInTheDocument();
    expect(await screen.findByText(/R08 Outbound calls: weight 0.60, target 20, achieved 5/)).toBeInTheDocument();
    expect(screen.getByText("Counted")).toBeInTheDocument();
    expect(screen.getByText("No KPI rule")).toBeInTheDocument();
    expect(screen.getByText(/No Product Proposal KPI exists/)).toBeInTheDocument();
  });

  it("plans a meeting, and a missed meeting is rescheduled with a reason instead of being marked held", async () => {
    const past = new Date(Date.now() - 3600_000).toISOString();
    const d: PipelineDetail = { id: 1, stage: "OPEN", lifecycle: "ACTIVE", kind: "DM_LEAD", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], origin: "DM_LEAD", lead_id: 3, client_id: null,
      name: "Lead Lata", interested_at: null, version: 1, followup_at: null, bucket: "other", last_activity_at: null, proposals: [], calls: [], events: [], goal_planning: [],
      meetings: [{ id: 9, starts_at: past, ends_at: past, purpose: "Proposal", mode: "IN_PERSON", location: "", status: "SCHEDULED", reason: "", rescheduled_from: null, version: 2 }] };
    let posted: Record<string, unknown> | null = null;
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/1/", () => HttpResponse.json(d)),
      http.post("*/api/v1/crm/pipeline/1/meetings/9/not-held/", async ({ request }) => { posted = (await request.json()) as Record<string, unknown>; return HttpResponse.json({ ...d.meetings![0], id: 10 }, { status: 201 }); }));
    renderApp("/crm/rm-pipeline/1");
    expect(await screen.findByRole("button", { name: "Meeting held" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reschedule" }));
    expect(posted).toBeNull(); // a reason and a new date are mandatory
    await userEvent.type(screen.getByLabelText(/Reason it did not happen/), "Client was travelling");
    await userEvent.type(screen.getByLabelText("New meeting start"), "2099-01-05T11:00");
    await userEvent.type(screen.getByLabelText("Ends"), "2099-01-05T12:00");
    await userEvent.click(screen.getByRole("button", { name: "Reschedule" }));
    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted).toMatchObject({ version: 2, reason: "Client was travelling" });
  });
});

describe("Source journey and analytics", () => {
  it("shows the first verified business and per-product amounts that are never added together", async () => {
    const J: SourceJourney = { lead: 7, ref: "L-000007", stage: "CONVERTED", source: "META_ADS", campaign: "Diwali", dm_employee: "Dev DM", current_rm: "Ravi RM",
      note: "Funnel trace only. This is not marketing ROI.", client_relationship_id: "C-0007",
      first_verified_business: { date: "2026-12-10", product: "SIP", amount: "5000", basis: "monthly instalment", route: "TRANSACTION", reference: "TXN-1", lead_id: 7, client_relationship_id: "C-0007" },
      verified_business: { events: 2, reversed_events: 1, by_product: [{ product: "SIP", basis: "monthly instalment", events: 1, amount: "5000" }, { product: "LOAN", basis: "disbursed amount", events: 1, amount: "2500000" }], subsequent: [] },
      steps: [{ step: "FIRST_CALL", at: "2026-12-02T05:00:00Z", by: null, detail: {} }, { step: "FINANCE_GOAL", at: "2026-12-03T05:00:00Z", by: null, detail: {} }] };
    server.use(signedInAs("Digital Marketing Executive"), http.get("*/api/v1/leads/7/source-journey/", () => HttpResponse.json(J)));
    renderApp("/leads/7/source-journey");
    expect(await screen.findByLabelText("First verified business")).toHaveTextContent("SIP");
    const table = screen.getByRole("table", { name: "Verified business by product" });
    expect(within(table).getByText("monthly instalment")).toBeInTheDocument();
    expect(within(table).getByText("disbursed amount")).toBeInTheDocument();
    expect(screen.getByText(/reversed or voided/)).toBeInTheDocument();
    expect(screen.getByText("Finance goal recorded")).toBeInTheDocument();
    expect(screen.queryByText(/total/i)).not.toBeInTheDocument();
  });

  it("the analytics page sends its filters and shows the new columns", async () => {
    const seen: string[] = [];
    const A: SourceAnalytics = { dimension: "source", total_leads: 2, total_rows: 1, page: 1, page_size: 25, filters: { start: null, end: null, source: null, rm: null },
      note: "Not marketing ROI.", rows: [{ key: "META_ADS", leads: 2, assigned: 2, contacted: 2, interested: 1, product_proposals: 1, converted: 1, first_verified_business: 1, reversed_events: 0,
        first_business_date_earliest: "2026-12-10", first_business_date_latest: "2026-12-10", avg_days_lead_to_first_business: 9, first_business_by_product: [{ product: "SIP", basis: "monthly instalment", events: 1, amount: "5000" }], all_verified_by_product: [] }] };
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/source-analytics/", ({ request }) => { seen.push(new URL(request.url).search); return HttpResponse.json(A); }));
    renderApp("/leads/source-analytics");
    expect(await screen.findByText("META_ADS")).toBeInTheDocument();
    expect(screen.getByText("avg days to first business".replace("avg days to first business", "Avg days to first business"))).toBeInTheDocument();
    expect(screen.getByText(/SIP ₹5,000 \(monthly instalment, 1\)/)).toBeInTheDocument();
    expect(seen[0]).toContain("dimension=source");
  });
});
