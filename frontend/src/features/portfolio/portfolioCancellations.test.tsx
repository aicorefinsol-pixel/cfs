/** Portfolio Package 3 follow-up: cancellation requests, retry, the baseline guard on Accept All and executed-amount validation. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import {
  access, cancellationInfo, cancellationItem, changes, NOT_FOUND, SECTION, serveProposal, task, type Write,
} from "../../test/portfolioChanges";
import type { CancellationItem, PortfolioAccess, PortfolioTask } from "./changesApi";

vi.setConfig({ testTimeout: 40000 });

const POSITIVE = "Enter an amount greater than zero, or leave it blank if it is not available.";

function serveOps(acc: PortfolioAccess | "off", opts: { task?: PortfolioTask; cancellations?: CancellationItem[]; retryResponse?: unknown } = {}) {
  const writes: Write[] = [];
  let current: PortfolioTask | null = null; // the task as the server holds it after a write
  const record = async (request: Request) => { writes.push({ method: request.method, path: new URL(request.url).pathname.replace("/api/v1", ""), body: await request.json() }); };
  server.use(
    http.get("*/api/v1/portfolio-reviews/access/", () => (acc === "off" ? HttpResponse.json(NOT_FOUND, { status: 404 }) : HttpResponse.json(acc))),
    http.get("*/api/v1/portfolio-tasks/:id/", () => HttpResponse.json(current ?? opts.task ?? task())),
    http.post("*/api/v1/portfolio-tasks/:id/execute/", async ({ request }) => { await record(request); return HttpResponse.json(task({ status: "EXECUTED", can_execute: false })); }),
    http.post("*/api/v1/portfolio-tasks/:id/cancellation-requests/", async ({ request }) => {
      await record(request);
      current = task({ can_execute: false, can_request_cancellation: false, cancellation: cancellationInfo({ can_decide: false }) });
      return HttpResponse.json(current);
    }),
    http.get("*/api/v1/portfolio-cancellations/", () => HttpResponse.json({ results: opts.cancellations ?? [cancellationItem()] })),
    http.post("*/api/v1/portfolio-cancellations/:id/decide/", async ({ request }) => { await record(request); return HttpResponse.json(cancellationItem({ status: "APPROVED" })); }),
  );
  return { writes };
}

describe("Cancellation request (Operations task)", () => {
  it("requires a reason, then posts exactly {reason}", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: task({ can_request_cancellation: true }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Request cancellation" }));
    await userEvent.click(form.getByRole("button", { name: "Submit cancellation request" }));
    expect(await form.findByText("A reason is required.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.type(form.getByLabelText("Reason for cancellation"), "Client withdrew");
    await userEvent.click(form.getByRole("button", { name: "Submit cancellation request" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toEqual({ method: "POST", path: "/portfolio-tasks/7/cancellation-requests/", body: { reason: "Client withdrew" } });
    expect(await screen.findByText(/A cancellation request is pending/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Request cancellation" })).toBeNull();
  });

  it("does not offer the form when the server says the person cannot request cancellation", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }));
    renderApp("/portfolio-changes/7");
    await screen.findByRole("form", { name: "Execute this change" });
    expect(screen.queryByRole("form", { name: "Request cancellation" })).toBeNull();
  });

  it("a pending request hides the execution form, shows why and shows the request", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { task: task({ can_execute: false, cancellation: cancellationInfo({ can_decide: false }) }) });
    renderApp("/portfolio-changes/7");
    expect(await screen.findByText(/A cancellation request is pending/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Execute this change" })).toBeNull();
    const section = within(screen.getByRole("region", { name: "Cancellation request" }));
    expect(section.getByText("Client withdrew the instruction")).toBeInTheDocument();
    expect(section.getByText(/Olive Ops on 2026-11-15/)).toBeInTheDocument();
  });

  it("a cancelled task shows the badge, the decision, the retry links and no execution form", async () => {
    server.use(signedInAs("HR"));
    const cancelled = task({
      status: "CANCELLED", can_execute: false, retry_of: { id: 3 }, retried_by: [{ id: 9, status: "PENDING" }],
      cancellation: cancellationInfo({ status: "APPROVED", decided_by_name: "Asha Admin", decided_at: "2026-11-15T12:00:00Z", decision_note: "Agreed", can_decide: false }),
    });
    serveOps(access({ can_execute: true }), { task: cancelled });
    renderApp("/portfolio-changes/7");
    expect(await screen.findByText("Cancelled")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Execute this change" })).toBeNull();
    const section = within(screen.getByRole("region", { name: "Cancellation request" }));
    expect(section.getByText("Approved")).toBeInTheDocument();
    expect(section.getByText("Agreed")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "task #3" })).toHaveAttribute("href", "/portfolio-changes/3");
    expect(screen.getByRole("link", { name: "task #9" })).toHaveAttribute("href", "/portfolio-changes/9");
  });

  it("the queue status filter has a Cancelled option", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }));
    server.use(http.get("*/api/v1/portfolio-tasks/", () => HttpResponse.json({ results: [task({ status: "CANCELLED", can_execute: false })] })));
    renderApp("/portfolio-changes");
    await screen.findByRole("table", { name: "Portfolio change tasks" });
    await userEvent.click(screen.getByRole("combobox", { name: "Status" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["All", "Pending", "Executed", "Cancelled"]);
  });
});

describe("Cancellation requests (Admin)", () => {
  it("approves with a mandatory note and posts the exact body; Admin has no execution or review controls", async () => {
    server.use(signedInAs("Admin"));
    const { writes } = serveOps(access({ can_decide_cancellations: true }));
    renderApp("/portfolio-cancellations");
    await screen.findByRole("table", { name: "Cancellation requests" });
    await userEvent.click(screen.getByRole("button", { name: "Approve cancellation 12" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: "Confirm approve" }));
    expect(await dialog.findByText("A note is required.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.type(dialog.getByLabelText("Decision note"), "Agreed with the RM");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm approve" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toEqual({ method: "POST", path: "/portfolio-cancellations/12/decide/", body: { version: 1, approve: true, note: "Agreed with the RM" } });
    expect(screen.queryByRole("button", { name: /Execute|Record/ })).toBeNull();
  });

  it("rejects with a mandatory note and approve:false", async () => {
    server.use(signedInAs("Admin"));
    const { writes } = serveOps(access({ can_decide_cancellations: true }));
    renderApp("/portfolio-cancellations");
    await userEvent.click(await screen.findByRole("button", { name: "Reject cancellation 12" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: "Confirm reject" }));
    expect(await dialog.findByText("A note is required.")).toBeInTheDocument();
    await userEvent.type(dialog.getByLabelText("Decision note"), "Still required");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm reject" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toEqual({ version: 1, approve: false, note: "Still required" });
  });

  it("shows an explanation instead of buttons when can_decide is false", async () => {
    server.use(signedInAs("Admin"));
    serveOps(access({ can_decide_cancellations: true }), { cancellations: [cancellationItem({ can_decide: false })] });
    renderApp("/portfolio-cancellations");
    expect(await screen.findByText(/You cannot decide this request/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve|Reject/ })).toBeNull();
  });

  it("is unavailable without the capability", async () => {
    server.use(signedInAs("Admin"));
    serveOps(access());
    renderApp("/portfolio-cancellations");
    expect(await screen.findByText("This page is not available to you.")).toBeInTheDocument();
  });
});

describe("Navigation: cancellation requests", () => {
  it("appears only for can_decide_cancellations", async () => {
    server.use(signedInAs("Admin"));
    serveOps(access({ can_decide_cancellations: true }));
    renderApp("/settings"); // 25 Dec 2026: an Admin finds it as a Settings tab
    const nav = within(await screen.findByRole("navigation", { name: "Settings tabs" }));
    expect(await nav.findByRole("link", { name: "Cancellation requests" })).toHaveAttribute("href", "/portfolio-cancellations");
  });

  it("is absent otherwise", async () => {
    server.use(signedInAs("Admin"));
    serveOps(access({ can_handle_escalations: true }));
    renderApp("/settings");
    const nav = within(await screen.findByRole("navigation", { name: "Settings tabs" }));
    await nav.findByRole("link", { name: "Portfolio escalations" });
    expect(nav.queryByRole("link", { name: "Cancellation requests" })).toBeNull();
  });
});

describe("Retry of a cancelled task (RM, on the review page)", () => {
  const CANCELLATION = { reason: "Client withdrew the instruction", decision_note: "Agreed, nothing was executed", decided_by_name: "Asha Admin", decided_at: "2026-11-15T12:00:00Z" };
  const summary = (over: Record<string, unknown> = {}) => ({
    id: 7, area_label: "Lump Sum", product_display: "Example Fund A — Example AMC", status: "CANCELLED", review_status: null, escalation_open: false,
    retry_of: null, retried_by: [], cancellation: CANCELLATION, can_retry: true, ...over,
  });
  const approved = (tasks: unknown[]) => changes({
    status: "APPROVED", capabilities: { can_edit: false, can_submit: false, can_revise: false, can_accept_all: false, can_reject_all: false },
    current_revision: { number: 1, status: "SUBMITTED", version: 2, confirms_no_change: false, notes: "", sections: [SECTION] }, tasks: tasks as never,
  });

  it("shows the cancelled task with the reason, the Admin note and a Retry button; Retry posts to the task endpoint and opens the returned draft", async () => {
    server.use(signedInAs("Relationship Manager"));
    const retryWrites: string[] = [];
    serveProposal({ payload: approved([summary()]) });
    server.use(
      http.post("*/api/v1/portfolio-tasks/:id/retry/", ({ params }) => {
        retryWrites.push(String(params.id));
        return HttpResponse.json({ review_id: 8, changes: changes({ review_id: 8 }) });
      }),
      http.get("*/api/v1/portfolio-reviews/8/changes/", () => HttpResponse.json(changes({ review_id: 8 }))),
    );
    renderApp("/clients/reviews/5");
    const table = within(await screen.findByRole("table", { name: "Operations tasks" }));
    expect(table.getByText("Cancelled")).toBeInTheDocument();
    expect(table.getByText(/Client withdrew the instruction/)).toBeInTheDocument();
    expect(table.getByText(/Agreed, nothing was executed/)).toBeInTheDocument();
    expect(table.getByText(/Decided by Asha Admin on 2026-11-15/)).toBeInTheDocument();
    expect(table.queryByRole("link")).toBeNull(); // the RM has no route to the Operations task page
    await userEvent.click(table.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retryWrites).toEqual(["7"]));
    expect(await screen.findByRole("button", { name: "Add Another Product" })).toBeInTheDocument(); // the draft's editor
    expect(screen.queryByRole("table", { name: "Operations tasks" })).toBeNull();
  });

  it("hides Retry when can_retry is false (for example for an Admin or Boss)", async () => {
    server.use(signedInAs("Admin"));
    serveProposal({ payload: approved([summary({ can_retry: false })]) });
    renderApp("/clients/reviews/5");
    const table = within(await screen.findByRole("table", { name: "Operations tasks" }));
    expect(table.getByText("Cancelled")).toBeInTheDocument();
    expect(table.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("an already-retried task shows Retried by and no Retry; the retry shows Retry of", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal({ payload: approved([summary({ can_retry: false, retried_by: [{ id: 9, status: "PENDING" }] }),
      summary({ id: 9, status: "PENDING", cancellation: null, can_retry: false, retry_of: { id: 7 } })]) });
    renderApp("/clients/reviews/5");
    const table = within(await screen.findByRole("table", { name: "Operations tasks" }));
    expect(table.getByText("Retried by task #9")).toBeInTheDocument();
    expect(table.getByText("Retry of task #7")).toBeInTheDocument();
    expect(table.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("shows the server's message when the client already has a review in progress", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal({ payload: approved([summary()]) });
    server.use(http.post("*/api/v1/portfolio-tasks/:id/retry/", () =>
      HttpResponse.json({ code: "conflict", message: "This client already has a review in progress.", fields: {} }, { status: 409 })));
    renderApp("/clients/reviews/5");
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/already has a review in progress/)).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Operations tasks" })).toBeInTheDocument(); // stays on the review
  });

  it("the Operations task page refuses someone without Operations access", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveOps(access());
    renderApp("/portfolio-changes/7");
    expect(await screen.findByText("This page is not available to you.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
  });

  it("shows the Retry-of chip on a retried section in the editor and sends the link back on save", async () => {
    server.use(signedInAs("Relationship Manager"));
    const payload = changes({
      current_revision: { number: 1, status: "DRAFT", version: 2, confirms_no_change: false, notes: "", sections: [{ ...SECTION, retry_of_task_id: 7 }] },
    });
    const { writes } = serveProposal({ payload });
    renderApp("/clients/reviews/5");
    expect(await screen.findByText("Retry of task #7")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect((writes[0].body as { sections: { retry_of_task_id?: number }[] }).sections[0].retry_of_task_id).toBe(7);
  });
});

describe("Admin decision with a stale or missing baseline", () => {
  const submitted = (baseline: "STALE" | "MISSING" | "CURRENT", acceptAll: boolean) => changes({
    status: "SUBMITTED", baseline_status: baseline,
    capabilities: { can_edit: false, can_submit: false, can_revise: false, can_accept_all: acceptAll, can_reject_all: true },
    current_revision: { number: 2, status: "SUBMITTED", version: 3, confirms_no_change: false, notes: "", sections: [SECTION] },
  });

  it.each([
    ["STALE", /holdings baseline was replaced after this review was submitted/],
    ["MISSING", /submitted before the baseline safeguard/],
  ] as const)("%s: Accept All is disabled with an explanation and Reject All is pre-filled", async (baseline, message) => {
    server.use(signedInAs("Admin"));
    const { writes } = serveProposal({ payload: submitted(baseline, false), response: () => HttpResponse.json(submitted(baseline, false)) });
    renderApp("/clients/reviews/5");
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accept All" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Reject All" }));
    const dialog = within(await screen.findByRole("dialog"));
    const reason = dialog.getByLabelText("Reason for rejecting");
    expect(reason).toHaveValue("Please refresh this review against the client's current holdings and resubmit.");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm Reject All" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/reject-all/", body: { reason: "Please refresh this review against the client's current holdings and resubmit." } });
  });

  it("a current baseline keeps Accept All enabled and the reject reason empty", async () => {
    server.use(signedInAs("Admin"));
    serveProposal({ payload: submitted("CURRENT", true) });
    renderApp("/clients/reviews/5");
    expect(await screen.findByRole("button", { name: "Accept All" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Reject All" }));
    expect(within(await screen.findByRole("dialog")).getByLabelText("Reason for rejecting")).toHaveValue("");
  });
});

describe("Executed amount must be greater than zero", () => {
  it.each(["0", "0.00", "-5"])("refuses %s with the exact message and sends nothing", async (value) => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }));
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    await userEvent.type(form.getByLabelText("Executed amount"), value);
    await userEvent.type(form.getByLabelText("Identifier"), "F-1");
    await userEvent.type(form.getByLabelText("Evidence reference"), "Mail");
    await userEvent.click(form.getByLabelText("Closure"));
    await userEvent.click(await screen.findByRole("option", { name: "Full" }));
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    expect(await form.findByText(POSITIVE)).toBeInTheDocument();
    expect(writes).toHaveLength(0);
  });

  it("refuses zero for a SIP-style form too and still sends a blank amount as null", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: task({ area: "SIP_MONTHLY", area_label: "SIP (Monthly)", existing: null }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    await userEvent.type(form.getByLabelText("Executed amount"), "0");
    await userEvent.type(form.getByLabelText("Identifier"), "F-1");
    await userEvent.type(form.getByLabelText("Evidence reference"), "Mail");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    expect(await form.findByText(POSITIVE)).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.clear(form.getByLabelText("Executed amount"));
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect((writes[0].body as { executed_amount: unknown }).executed_amount).toBeNull();
  });
});
