/** RM pipeline (Dec 2026): follow-up order, one proposal per product, Interested from the lead page,
 * DM source journey. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { MyLead, PipelineDetail, PipelineList, PipelineRow, SourceJourney } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const ROW = { kind: "DM_LEAD" as const, lifecycle: "ACTIVE" as const, allowed_outcomes: ["CONVERT", "NOT_INTERESTED"] as PipelineRow["allowed_outcomes"], lead_id: 1, client_id: null, product: "", status: "OPEN", products: [], followup_source: "", overdue_seconds: 0,
  last_activity_at: null, rm_id: 1, opened_at: "2026-12-01T05:00:00Z", potential_value: null };
const LIST: PipelineList = { as_of: "2026-12-13T05:00:00Z", counts: { overdue: 1, today: 0, upcoming: 1, other: 0 }, pending_closure: [], items: [
  { ...ROW, id: 1, name: "Overdue Olive", bucket: "overdue", followup_at: "2026-12-12T05:00:00Z", overdue_seconds: 90000 },
  { ...ROW, id: 2, name: "Upcoming Uma", bucket: "upcoming", followup_at: "2026-12-20T05:00:00Z", products: ["SIP", "LOAN"] }] };
const DETAIL: PipelineDetail = { id: 5, stage: "OPEN", lifecycle: "ACTIVE", kind: "DM_LEAD", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], origin: "DM_LEAD", lead_id: 7, client_id: null, name: "Asha Verma", interested_at: "2026-12-13T05:00:00Z", version: 1,
  followup_at: null, bucket: "other", last_activity_at: null, goal_planning: [], calls: [], events: [], proposals: [
    { id: 11, product: "SIP", expected_amount: "50000", notes: "", proposed_at: "2026-12-13T05:00:00Z", response: "PENDING", responded_at: null, interest_level: "", objection: "", next_followup_at: null, request_id: null, request_status: "", version: 1 }] };
const MINE: MyLead = { insurance_type: null, insurance_type_details: "", id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur", product_interest: "", stage: "ASSIGNED",
  assigned_at: "2026-10-13T05:00:00Z", call_history: [], next_followup_at: null, closure_pending: null, last_closure_rejection: null };

describe("RM pipeline", () => {
  it("lists one row per customer, overdue first, with the overdue duration", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/", () => HttpResponse.json(LIST)));
    renderApp("/crm/rm-pipeline");
    await screen.findByText("Overdue Olive");
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Overdue Olive");
    expect(rows[0]).toHaveTextContent("1d 1h");
    expect(rows[1]).toHaveTextContent("SIP, LOAN");
    expect(screen.getByText("Overdue: 1")).toBeInTheDocument();
  });

  it("shows the call and meeting sections, no Financial Goal, and only the products not yet proposed", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/pipeline/5/", () => HttpResponse.json(DETAIL)));
    renderApp("/crm/rm-pipeline/5");
    expect(await screen.findByRole("heading", { name: "Meeting Follow-up" })).toBeInTheDocument();
    expect(screen.queryByText(/never counts as revenue/)).toBeNull();
    expect(screen.getByLabelText("SIP proposal")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Propose a product"));
    const options = screen.getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["LUMPSUM", "INSURANCE", "LOAN"]);
  });

  it("the lead page offers Interested and Not Interested, and Interested opens the pipeline item", async () => {
    let posted: unknown = null;
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)),
      http.get("*/api/v1/crm/pipeline/5/", () => HttpResponse.json(DETAIL)),
      http.post("*/api/v1/crm/pipeline/interested/", async ({ request }) => { posted = await request.json(); return HttpResponse.json({ id: 5, created: true }, { status: 201 }); }));
    renderApp("/my-leads/7");
    expect(await screen.findByRole("button", { name: "Not Interested" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Convert to client" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Interested" }));
    expect(await screen.findByText(/Product proposals/)).toBeInTheDocument();
    expect(posted).toMatchObject({ lead: 7 });
  });
});

describe("Source journey (DM / Admin)", () => {
  it("renders the trace and says it is not marketing ROI", async () => {
    const J: SourceJourney = { lead: 7, ref: "L-000007", stage: "ASSIGNED", source: "META_ADS", campaign: "Diwali", dm_employee: "Dev DM", current_rm: "Ravi RM",
      note: "Funnel trace only. This is not marketing ROI: no spend or profit is measured here.",
      client_relationship_id: "C-0007", first_verified_business: { date: "2026-12-10", product: "SIP", amount: "5000", basis: "monthly instalment", route: "TRANSACTION", reference: "TXN-1", lead_id: 7, client_relationship_id: "C-0007" },
      verified_business: { events: 2, reversed_events: 1, by_product: [{ product: "SIP", basis: "monthly instalment", events: 1, amount: "5000" }, { product: "LOAN", basis: "disbursed amount", events: 1, amount: "2500000" }], subsequent: [] },
      steps: [{ step: "SUBMITTED", at: "2026-12-01T05:00:00Z", by: "Dev", detail: {} }, { step: "INTERESTED", at: "2026-12-02T05:00:00Z", by: null, detail: {} }] };
    server.use(signedInAs("Digital Marketing Executive"), http.get("*/api/v1/leads/7/source-journey/", () => HttpResponse.json(J)));
    renderApp("/leads/7/source-journey");
    expect(await screen.findByText("Marked Interested")).toBeInTheDocument();
    expect(screen.getByText(/not marketing ROI/)).toBeInTheDocument();
    expect(screen.getByText("Campaign: Diwali")).toBeInTheDocument();
  });
});
