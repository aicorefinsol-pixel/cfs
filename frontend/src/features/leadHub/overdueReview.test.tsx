import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeadBlock, SlaClock } from "./leadHubApi";

const emp = (id: number, n: string) => ({ id, full_name: n });
const sla = (over: Partial<SlaClock> = {}): SlaClock => ({
  id: 11, stage: "INS_FIRST_TOUCH", label: "Insurance first touch", cycle: 1, started_at: "2026-12-07T04:00:00Z", due_at: "2026-12-07T06:00:00Z",
  completed_at: null, clock: "WORKING", hours: 2, working_days: null, state: "OVERDUE", seconds_remaining: 0, overdue_seconds: 7200,
  server_now: "2026-12-07T08:00:00Z", employee: emp(9, "Ishaan"), responsible: emp(9, "Ishaan"), completed_by: null,
  overdue_flagged_at: "2026-12-07T06:05:00Z", reason: { text: "Client travelling", submitted_at: "2026-12-07T08:00:00Z" }, reason_required: false,
  review: { id: 1, status: "PENDING_REVIEW", reviewed_at: null, admin_comment: "" }, ...over,
});
const overdueRow = (over = {}) => ({ ...sla(), lead_id: 5, lead_no: "LD-000005", lead_name: "Meera Shah", product: "INSURANCE", review_status: "PENDING_REVIEW", ...over });
const caseView = (over = {}) => ({
  ...overdueRow(), source: "Sonia Source", department: "Insurance", assigned_employee: "Ishaan", reviewed_by: null, reviewed_at: null,
  admin_comment: "", trail: [{ kind: "SUBMITTED", status_after: "PENDING_REVIEW", comment: "Client travelling", by: "ishaan", at: "2026-12-07T08:00:00Z" }], ...over,
});

describe("Admin overdue cases review (extends the existing Overdue stages report)", () => {
  it("lists the review status and the original deadline, and an Admin can accept", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/lead-management/overdue/", () => HttpResponse.json({ results: [overdueRow()] })),
      http.get("*/api/v1/lead-management/sla/11/case/", () => HttpResponse.json(caseView())),
      http.post("*/api/v1/lead-management/sla/11/review/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ sla: 11, status: "ACCEPTED" });
      }),
    );
    renderApp("/business-leads?view=reports");
    const table = await screen.findByRole("table", { name: "Overdue stages" });
    expect(await within(table).findByText("Pending review")).toBeInTheDocument();
    expect(within(table).getByText("Client travelling")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Review" }));
    const panel = await screen.findByLabelText("Overdue case review");
    expect(within(panel).getByText(/Source: Sonia Source/)).toBeInTheDocument();
    expect(within(panel).getByText(/never moved/)).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(posted).toEqual([{ decision: "ACCEPT", comment: "" }]));
  });

  it("rejecting or asking for clarification needs a comment", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/lead-management/overdue/", () => HttpResponse.json({ results: [overdueRow()] })),
      http.get("*/api/v1/lead-management/sla/11/case/", () => HttpResponse.json(caseView())),
      http.post("*/api/v1/lead-management/sla/11/review/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ sla: 11, status: "CLARIFICATION_REQUIRED" });
      }),
    );
    renderApp("/business-leads?view=reports");
    await userEvent.click(await screen.findByRole("button", { name: "Review" }));
    const panel = await screen.findByLabelText("Overdue case review");
    const ask = within(panel).getByRole("button", { name: "Request clarification" });
    expect(ask).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "Reject" })).toBeDisabled();
    await userEvent.type(within(panel).getByLabelText(/Admin comment/), "Which days?");
    await userEvent.click(ask);
    await waitFor(() => expect(posted).toEqual([{ decision: "REQUEST_CLARIFICATION", comment: "Which days?" }]));
  });
});

describe("Employee side of the review and the Not Interested stop", () => {
  const block = (slas: SlaClock[]): LeadBlock => ({
    lead_no: "LD-000005", workflow: "INS_V2", origin: "EMPLOYEE", assigned_rm: null, existing_client: null, parent: null, requests: [],
    slas, abilities: { can_submit_overdue_reason: true }, work_credits: [], role_of_viewer: "processor", loan: null,
  } as unknown as LeadBlock);
  const ws = (lead: LeadBlock) => ({ id: 5, version: 4, lead, info: { stage: "CONTACTED", status: "IN_PROGRESS", name: "Meera Shah" }, business_transactions: [], insurance_record: null, credit: null });

  it("the employee answers a clarification request and it goes back for review", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Insurance Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(ws(block([sla({ review: { id: 1, status: "CLARIFICATION_REQUIRED", reviewed_at: "2026-12-08T04:00:00Z", admin_comment: "Which days?" } })])))),
      http.post("*/api/v1/lead-management/sla/11/respond/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ sla: 11, status: "PENDING_REVIEW" });
      }),
    );
    renderApp("/business-leads/5");
    const form = await screen.findByRole("form", { name: "Respond to review Insurance first touch" });
    expect(within(form).getByText(/Which days\?/)).toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText(/Your response/), "12 and 13 Dec");
    await userEvent.click(within(form).getByRole("button", { name: "Send response" }));
    await waitFor(() => expect(posted).toEqual([{ response: "12 and 13 Dec" }]));
  });

  it("a clock stopped by Not Interested is shown as stopped, not overdue, and asks for no reason", async () => {
    server.use(
      signedInAs("Insurance Manager"),
      http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(ws(block([sla({ state: "STOPPED", overdue_seconds: 0, reason: null, review: null, stopped_at: "2026-12-07T05:00:00Z", stop_reason: "Bought elsewhere" })])))),
    );
    renderApp("/business-leads/5");
    expect(await screen.findByText(/Insurance first touch: stopped \(lead closed as Not Interested\)/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: /Overdue reason/ })).not.toBeInTheDocument();
  });
});
