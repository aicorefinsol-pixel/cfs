import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClosureRecord, ClosureRmView, LeadCallHistory, LeadDetail, MyLead } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const MINE: MyLead = { insurance_type: null, insurance_type_details: "", id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur",
  product_interest: "", stage: "ASSIGNED", assigned_at: "2026-10-13T05:00:00Z", call_history: [], next_followup_at: null,
  closure_pending: null, last_closure_rejection: null };
const PENDING_RM: ClosureRmView = { id: 3, status: "PENDING", reason: "Has own adviser", requested_at: "2026-10-15T05:00:00Z",
  requested_by: "Previous RM", decision_note: "", decided_at: null };
const call = (id: number, by: string, notes: string): LeadCallHistory => ({ id, called_at: "2026-10-15T04:30:00Z", logged_at: "2026-10-15T04:31:00Z",
  outcome: "NO_ANSWER", outcome_label: "No answer", notes, next_followup_at: null, logged_by: by });

const rec = (over: Partial<ClosureRecord> = {}): ClosureRecord => ({ id: 3, status: "PENDING", reason: "Has own adviser", requested_at: "2026-10-15T05:00:00Z",
  requested_by: "Ravi RM", decided_at: null, decided_by: null, decision_note: "", ...over });
const DETAIL: LeadDetail = { insurance_type: null, insurance_type_details: "",
  id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur", product_interest: "", stage: "ASSIGNED",
  assigned_rm: 5, assigned_rm_name: "Rina RM", rm_inactive_reason: null, version: 4, created_at: "2026-10-13T05:00:00Z",
  marketing_remarks: "", assigned_at: "2026-10-13T05:00:00Z", events: [], assignments: [], call_history: [], next_followup_at: null,
  closure_requests: [rec()], closure_pending: true,
};

async function chooseEvidence(dialog: HTMLElement) {
  await userEvent.click(within(dialog).getByLabelText(/Evidence of the denial/));
  await userEvent.click(await screen.findByRole("option", { name: "Call recording" }));
  await userEvent.type(within(dialog).getByLabelText(/Evidence reference/), "REC-1");
}

describe("RM Not Interested request", () => {
  it("submits a reason, and shows the lead as open with a pending notice afterwards", async () => {
    let sent: Record<string, unknown> | null = null;
    let detail: MyLead = MINE;
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(detail)),
      http.post("*/api/v1/my-leads/7/closure-request/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        detail = { ...MINE, closure_pending: { ...PENDING_RM, requested_by: "You" } };
        return HttpResponse.json(detail.closure_pending, { status: 201 });
      }),
    );
    renderApp("/my-leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Not Interested" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Submit request" })).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Has own adviser");
    expect(within(dialog).getByRole("button", { name: "Submit request" })).toBeDisabled(); // evidence required
    await chooseEvidence(dialog);
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    await waitFor(() => expect(sent).toEqual({ reason: "Has own adviser", evidence_kind: "CALL_RECORDING", evidence_ref: "REC-1" }));
    expect(await screen.findByText(/pending Marketing review/)).toBeInTheDocument();
    expect(screen.getByText(/Submitted by You/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Not Interested" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save call" })).toBeInTheDocument();       // lead still workable
  });

  it("shows server validation and conflict errors", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)),
      http.post("*/api/v1/my-leads/7/closure-request/", () => HttpResponse.json(
        { code: "validation_error", message: "Please correct the highlighted fields.", fields: { reason: ["Give a reason of at least 5 characters."] } }, { status: 400 })),
    );
    renderApp("/my-leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Not Interested" }));
    await userEvent.type(screen.getByLabelText(/Reason/), "no");
    await chooseEvidence(screen.getByRole("dialog"));
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));
    expect(await screen.findByText("Give a reason of at least 5 characters.")).toBeInTheDocument();
  });

  it("shows a server conflict when a request is already pending", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)),
      http.post("*/api/v1/my-leads/7/closure-request/", () => HttpResponse.json(
        { code: "closure_already_pending", message: "A Not Interested request is already pending for this lead.", fields: {} }, { status: 409 })),
    );
    renderApp("/my-leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Not Interested" }));
    await userEvent.type(screen.getByLabelText(/Reason/), "Not interested anymore");
    await chooseEvidence(screen.getByRole("dialog"));
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already pending");
  });

  it("the new RM sees a carried-over request as from the Previous RM, with no way to file another", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json({ ...MINE, closure_pending: PENDING_RM })));
    renderApp("/my-leads/7");
    expect(await screen.findByText(/Submitted by Previous RM/)).toBeInTheDocument();
    expect(screen.getByText(/Has own adviser/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Not Interested" })).not.toBeInTheDocument();
  });

  it("shows Marketing's rejection note and lets the RM ask again", async () => {
    const rejected: ClosureRmView = { ...PENDING_RM, status: "REJECTED", requested_by: "You", decision_note: "Please try one more call", decided_at: "2026-10-15T06:00:00Z" };
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json({ ...MINE, last_closure_rejection: rejected })));
    renderApp("/my-leads/7");
    expect(await screen.findByText(/Please try one more call/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not Interested" })).toBeInTheDocument();
  });
});

describe("Call history labels for an RM", () => {
  it("shows You and Previous RM and never a real colleague name", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json({ ...MINE, call_history: [call(2, "You", "second call"), call(1, "Previous RM", "first call")] })));
    renderApp("/my-leads/7");
    const list = await screen.findByRole("list", { name: "Call history" });
    expect(within(list).getByText(/Logged by You on/)).toBeInTheDocument();
    expect(within(list).getByText(/Logged by Previous RM on/)).toBeInTheDocument();
    expect(within(list).getByText("first call")).toBeInTheDocument();
    expect(screen.queryByText(/Ravi RM/)).not.toBeInTheDocument();
  });
  it("Marketing still sees the real actor", async () => {
    server.use(signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json({ ...DETAIL, call_history: [call(1, "Ravi RM", "first call")] })));
    renderApp("/leads/7");
    expect(await screen.findByText(/Logged by Ravi RM on/)).toBeInTheDocument();
  });
});

describe("Marketing closure decision", () => {
  it("approves with the lead's current version and shows the lead as closed", async () => {
    let sent: Record<string, unknown> | null = null;
    let detail: LeadDetail = DETAIL;
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json(detail)),
      http.post("*/api/v1/leads/7/closure/decide/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        detail = { ...DETAIL, stage: "CLOSED", version: 5, closure_pending: false, closure_requests: [rec({ status: "APPROVED", decided_by: "Meera DM", decided_at: "2026-10-15T06:00:00Z" })] };
        return HttpResponse.json(detail);
      }),
    );
    renderApp("/leads/7");
    expect(await screen.findByText(/pending your decision/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve and close" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/closes the lead permanently/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve and close" }));
    await waitFor(() => expect(sent).toEqual({ decision: "APPROVE", version: 4, note: "" }));
    expect(await screen.findByText("Stage: Closed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(screen.getByText(/Decided by Meera DM/)).toBeInTheDocument();
  });

  it("requires a note to reject and sends it", async () => {
    let sent: Record<string, unknown> | null = null;
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)),
      http.post("*/api/v1/leads/7/closure/decide/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...DETAIL, closure_pending: false, closure_requests: [rec({ status: "REJECTED", decided_by: "Meera DM", decision_note: "Try again" })] });
      }),
    );
    renderApp("/leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = screen.getByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Reject request" });
    expect(submit).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/Decision note/), "Try again");
    await userEvent.click(submit);
    await waitFor(() => expect(sent).toEqual({ decision: "REJECT", version: 4, note: "Try again" }));
    expect(await screen.findByText(/Try again/)).toBeInTheDocument();
  });

  it("shows a stale-version conflict clearly", async () => {
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)),
      http.post("*/api/v1/leads/7/closure/decide/", () => HttpResponse.json(
        { code: "version_conflict", message: "This lead was changed by someone else. Reload and try again.", fields: {} }, { status: 409 })),
    );
    renderApp("/leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Approve and close" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Approve and close" }));
    expect(await screen.findByText("This lead was changed by someone else. Reload and try again.", { exact: true })).toBeInTheDocument();
  });

  it("Admin sees the history but no decision buttons", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)));
    renderApp("/leads/7");
    expect(await screen.findByText(/Not Interested requests/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve and close" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
  });
});

describe("Closure request queue (Leads page)", () => {
  const item = { request_id: 3, lead_id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", assigned_rm_name: "Rina RM",
    version: 4, reason: "Has own adviser", requested_by: "Ravi RM", requested_at: "2026-10-15T05:00:00Z" };
  const leads = http.get("*/api/v1/leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] }));
  it("lists pending requests and links to the lead", async () => {
    server.use(signedInAs("Digital Marketing Executive"), leads,
      http.get("*/api/v1/leads/closure-requests/", () => HttpResponse.json({ count: 1, next: null, previous: null, results: [item] })),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)));
    renderApp("/leads");
    const panel = await screen.findByRole("region", { name: "Pending Not Interested requests" });
    expect(await within(panel).findByText(/L-000007/)).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Review L-000007" }));
    expect(await screen.findByRole("heading", { name: /L-000007/ })).toBeInTheDocument();
  });
  it("shows an empty state and an error state", async () => {
    server.use(signedInAs("Digital Marketing Executive"), leads);
    renderApp("/leads");
    expect(await screen.findByText("No pending requests.")).toBeInTheDocument();
  });
  it("shows an error when the queue cannot load", async () => {
    server.use(signedInAs("Digital Marketing Executive"), leads,
      http.get("*/api/v1/leads/closure-requests/", () => HttpResponse.json({ code: "server_error", message: "Queue unavailable.", fields: {} }, { status: 500 })));
    renderApp("/leads");
    expect(await screen.findByText("Queue unavailable.")).toBeInTheDocument();
  });
});
