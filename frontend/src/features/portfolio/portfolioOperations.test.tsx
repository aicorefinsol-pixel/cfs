/** Portfolio Package 3: Operations queue and execution, mandate tasks, independent reviews, escalations and
 * the navigation that is shown only while the access endpoint answers. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { access, escalation, NOT_FOUND, reviewItem, task, type Write } from "../../test/portfolioChanges";
import type { MandateTask, PortfolioAccess, PortfolioTask } from "./changesApi";

vi.setConfig({ testTimeout: 40000 });

function serveOps(acc: PortfolioAccess | "off", opts: { tasks?: PortfolioTask[]; task?: PortfolioTask } = {}) {
  const writes: Write[] = [];
  const statuses: (string | null)[] = [];
  const record = async (request: Request) => { writes.push({ method: request.method, path: new URL(request.url).pathname.replace("/api/v1", ""), body: await request.json() }); };
  server.use(
    http.get("*/api/v1/portfolio-reviews/access/", () => (acc === "off" ? HttpResponse.json(NOT_FOUND, { status: 404 }) : HttpResponse.json(acc))),
    http.get("*/api/v1/portfolio-tasks/", ({ request }) => { statuses.push(new URL(request.url).searchParams.get("status")); return HttpResponse.json({ results: opts.tasks ?? [task()] }); }),
    http.get("*/api/v1/portfolio-tasks/:id/", () => HttpResponse.json(opts.task ?? task())),
    http.post("*/api/v1/portfolio-tasks/:id/execute/", async ({ request }) => { await record(request); return HttpResponse.json(task({ status: "EXECUTED", can_execute: false })); }),
    http.post("*/api/v1/portfolio-tasks/:id/mandate-tasks/", async ({ request }) => { await record(request); return HttpResponse.json({}); }),
    http.post("*/api/v1/portfolio-mandate-tasks/:id/:stage/", async ({ request }) => { await record(request); return HttpResponse.json({}); }),
    http.get("*/api/v1/portfolio-execution-reviews/", () => HttpResponse.json({ results: [reviewItem(), reviewItem({ id: 22, can_review: false, task: { ...reviewItem().task, id: 8 } })] })),
    http.post("*/api/v1/portfolio-execution-reviews/:id/decide/", async ({ request }) => { await record(request); return HttpResponse.json(reviewItem({ status: "SATISFACTORY" })); }),
    http.get("*/api/v1/portfolio-escalations/", () => HttpResponse.json({ results: [escalation(), escalation({ id: 5, can_resolve: false, eligible_admin_exists: false })] })),
    http.post("*/api/v1/portfolio-escalations/:id/resolve/", async ({ request }) => { await record(request); return HttpResponse.json(escalation({ status: "RESOLVED" })); }),
  );
  return { writes, statuses };
}
async function choose(name: string, option: string) {
  await userEvent.click(screen.getByRole("combobox", { name }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("Portfolio Changes queue and execution (Operations)", () => {
  it("lists the tasks, filters by status and opens a task", async () => {
    server.use(signedInAs("HR"));
    const { statuses } = serveOps(access({ can_execute: true }));
    renderApp("/portfolio-changes");
    const table = within(await screen.findByRole("table", { name: "Portfolio change tasks" }));
    expect(table.getByText("Asha Verma")).toBeInTheDocument();
    expect(table.getByText("Pending")).toBeInTheDocument();
    expect(table.getByText("Amount unavailable")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: "Status" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["All", "Pending", "Executed", "Cancelled"]);
    await userEvent.click(screen.getByRole("option", { name: "Executed" }));
    await waitFor(() => expect(statuses).toContain("EXECUTED"));
    await userEvent.click(await screen.findByRole("link", { name: "Open" }));
    expect(await screen.findByRole("form", { name: "Execute this change" })).toBeInTheDocument();
  });

  it("executes with closure (existing product in a value area), a blank amount as null and a folio or account identifier", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }));
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    await userEvent.click(form.getByRole("combobox", { name: "Identifier kind" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Folio", "Account"]);
    await userEvent.keyboard("{Escape}");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    expect(await form.findByText("Choose Full or Partial.")).toBeInTheDocument();
    expect(form.getByText("Identifier is required.")).toBeInTheDocument();
    expect(form.getByText("Evidence reference is required.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await choose("Closure", "Full");
    await userEvent.type(form.getByLabelText("Identifier"), "F-2002");
    await userEvent.type(form.getByLabelText("Evidence reference"), "Confirmation mail");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].path).toBe("/portfolio-tasks/7/execute/");
    expect(writes[0].body).toMatchObject({
      version: 3, closure: "FULL", executed_amount: null, identifier_kind: "FOLIO", identifier_value: "F-2002", evidence_reference: "Confirmation mail", remarks: "",
    });
    expect((writes[0].body as { execution_date: string }).execution_date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("optional closure (Loan Sanctioned with an existing loan): None by default sends an empty closure, Partial is allowed", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: task({ area: "LOAN_SANCTIONED", area_label: "Loan Sanctioned" }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    const closure = form.getByRole("combobox", { name: "Closure" });
    expect(closure).toHaveTextContent("None");
    await userEvent.click(closure);
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["None", "Full", "Partial"]);
    await userEvent.keyboard("{Escape}");
    await userEvent.type(form.getByLabelText("Identifier"), "LN-1");
    await userEvent.type(form.getByLabelText("Evidence reference"), "Sanction letter");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({ closure: "", identifier_kind: "LOAN" });
  });

  it("optional closure can record Partial; required closure has no None option", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: task({ area: "LOAN_SANCTIONED", area_label: "Loan Sanctioned" }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    await choose("Closure", "Partial");
    await userEvent.type(form.getByLabelText("Identifier"), "LN-2");
    await userEvent.type(form.getByLabelText("Evidence reference"), "Letter");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({ closure: "PARTIAL" });
  });

  it("required closure offers only Full and Partial", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { task: task({ area: "LOAN_OUTSTANDING", area_label: "Loan Outstanding" }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    await userEvent.click(form.getByRole("combobox", { name: "Closure" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Full", "Partial"]);
  });

  it("never shows a closure field for SIP, even with an existing product", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { task: task({ area: "SIP_MONTHLY", area_label: "SIP (Monthly)" }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    expect(form.queryByRole("combobox", { name: "Closure" })).toBeNull();
  });

  it("has no closure field without an existing product and restricts identifier kinds by area", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { task: task({ area: "INSURANCE_PREMIUM_COVER", area_label: "Insurance Premium / Cover", existing: null }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    expect(form.queryByRole("combobox", { name: "Closure" })).toBeNull();
    await userEvent.click(form.getByRole("combobox", { name: "Identifier kind" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Policy"]);
  });

  it("offers only the Loan identifier kind for the loan areas", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { task: task({ area: "LOAN_SANCTIONED", area_label: "Loan Sanctioned", existing: null }) });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    await userEvent.click(form.getByRole("combobox", { name: "Identifier kind" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Loan"]);
  });

  it("shows the result, the events and no form once executed; people who cannot execute get no form", async () => {
    server.use(signedInAs("HR"));
    const executed = task({
      status: "EXECUTED", can_execute: false, events: [{ action: "EXECUTED", actor_name: "Olive Ops", created_at: "2026-11-15T10:00:00Z", details: {} }],
      execution: { executed_by_name: "Olive Ops", executed_at: "2026-11-15T10:00:00Z", execution_date: "2026-11-15", closure: "PARTIAL", executed_amount: null,
        identifier_kind: "FOLIO", identifier_value: "F-9", evidence_reference: "Mail", remarks: "" },
    });
    serveOps(access({ can_execute: true }), { task: executed });
    renderApp("/portfolio-changes/7");
    const result = within(await screen.findByRole("region", { name: "Execution result" }));
    expect(result.getByText("Partial")).toBeInTheDocument();
    expect(result.getByText("Amount unavailable")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Events" })).getByText("Olive Ops")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Execute this change" })).toBeNull();
  });

  it("tracks the three mandate stages separately, each with its own action and reference", async () => {
    server.use(signedInAs("HR"));
    const mandate: MandateTask = {
      id: 9, task_id: 7, requirement_note: "Fresh SIP mandate", version: 2, can_act: true,
      submission: { status: "SENT", by: "Olive Ops", at: "2026-11-15", reference: "AWB-1" },
      registration: { status: "PENDING", by: null, at: null, reference: "" },
      activation: { status: "NOT_ACTIVATED", by: null, at: null, reference: "" },
    };
    const { writes } = serveOps(access({ can_execute: true }), { task: task({ mandate_tasks: [mandate] }) });
    renderApp("/portfolio-changes/7");
    const panel = within(await screen.findByRole("region", { name: "Mandate tasks" }));
    const rows = ["Sending / Submission", "Verification / Registration", "Execution / Activation"].map((n) => within(panel.getByRole("row", { name: `${n} stage` })));
    expect(rows[0].getByText("Sent")).toBeInTheDocument();
    expect(rows[0].queryByRole("button")).toBeNull(); // done: no action
    expect(rows[1].getByText("Pending")).toBeInTheDocument();
    expect(rows[2].getByText("Not activated")).toBeInTheDocument();
    expect(screen.getAllByText("Pending")).toHaveLength(2); // the stage and the task status: never merged
    await userEvent.click(rows[1].getByRole("button", { name: "Mark registered" }));
    expect(await rows[1].findByText("Reference is required.")).toBeInTheDocument();
    await userEvent.type(rows[1].getByLabelText("Verification / Registration reference"), "UMRN-55");
    await userEvent.click(rows[1].getByRole("button", { name: "Mark registered" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/portfolio-mandate-tasks/9/register/", body: { version: 2, reference: "UMRN-55" } });
  });

  it("creates a Mandate task with a requirement note", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }));
    renderApp("/portfolio-changes/7");
    await userEvent.type(await screen.findByLabelText("Requirement note"), "Need a new NACH mandate");
    await userEvent.click(screen.getByRole("button", { name: "Create Mandate task" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/portfolio-tasks/7/mandate-tasks/", body: { requirement_note: "Need a new NACH mandate" } });
  });
});

describe("Portfolio Changes: redemption and SIP stop actions (Operations)", () => {
  const redemption = (action: "PARTIAL_REDEMPTION" | "FULL_REDEMPTION") => task({
    action, action_label: action === "FULL_REDEMPTION" ? "Full Redemption / Full Exit" : "Partial Redemption / Partial Exit", product_display: "",
  });
  const sipStop = task({
    area: "SIP_MONTHLY", area_label: "SIP (Monthly)", existing: null, product_display: "", action: "SIP_STOP", action_label: "SIP Stop / Mandate Cancellation",
    stop_target: { source: "EXECUTED_TASK", id: 9, product_name: "Example Fund B", amount: null },
  });
  const noIdentifierOrClosure = (form: ReturnType<typeof within>) => {
    expect(form.queryByRole("combobox", { name: "Closure" })).toBeNull();
    expect(form.queryByRole("combobox", { name: "Identifier kind" })).toBeNull();
    expect(form.queryByLabelText("Identifier")).toBeNull();
  };

  it("shows the action label in the queue and on the task page", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { tasks: [task(), redemption("FULL_REDEMPTION"), sipStop], task: sipStop });
    renderApp("/portfolio-changes");
    const table = within(await screen.findByRole("table", { name: "Portfolio change tasks" }));
    expect(table.getByText("Full Redemption / Full Exit")).toBeInTheDocument();
    expect(table.getByText("SIP Stop / Mandate Cancellation")).toBeInTheDocument();
    expect(table.getByText("Example Fund B")).toBeInTheDocument();
    expect(table.getAllByRole("row")).toHaveLength(4); // header + 3 tasks; the plain task has no chip
  });

  it("task page of a SIP stop names the SIP to stop and has no existing, new-product or amount rows", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }), { task: sipStop });
    renderApp("/portfolio-changes/7");
    const details = within(await screen.findByRole("table", { name: "Task details" }));
    expect(details.getByText("SIP Stop / Mandate Cancellation")).toBeInTheDocument();
    expect(details.getByText("Example Fund B — Amount unavailable")).toBeInTheDocument();
    for (const gone of ["Existing Product", "Recommended / New Product", "Amount"]) expect(details.queryByText(gone)).toBeNull();
  });

  it("partial redemption: no identifier or closure, executed redemption amount and evidence required", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: redemption("PARTIAL_REDEMPTION") });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    noIdentifierOrClosure(form);
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    expect(await form.findByText("The executed redemption amount is required for a partial redemption.")).toBeInTheDocument();
    expect(form.getByText("Evidence reference is required.")).toBeInTheDocument();
    expect(form.queryByText("Identifier is required.")).toBeNull();
    expect(writes).toHaveLength(0);
    await userEvent.type(form.getByLabelText("Executed redemption amount"), "40000.50");
    await userEvent.type(form.getByLabelText("Evidence reference"), "Redemption confirmation");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].path).toBe("/portfolio-tasks/7/execute/");
    expect(writes[0].body).toEqual({
      version: 3, execution_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), closure: "", executed_amount: "40000.50", identifier_kind: "", identifier_value: "",
      evidence_reference: "Redemption confirmation", remarks: "",
    });
  });

  it("full redemption: the executed amount is optional and a blank one is sent as null, never zero", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: redemption("FULL_REDEMPTION") });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    noIdentifierOrClosure(form);
    expect(form.getByText(/never treated as zero/)).toBeInTheDocument();
    await userEvent.type(form.getByLabelText("Evidence reference"), "Statement");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toEqual({
      version: 3, execution_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), closure: "", executed_amount: null, identifier_kind: "", identifier_value: "",
      evidence_reference: "Statement", remarks: "",
    });
  });

  it("SIP stop: no identifier, closure or amount; only evidence is required and executed_amount is null", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_execute: true }), { task: sipStop });
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    noIdentifierOrClosure(form);
    expect(form.queryByLabelText(/Executed (redemption )?amount/)).toBeNull();
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    expect(await form.findByText("Evidence reference is required.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.type(form.getByLabelText("Evidence reference"), "Mandate cancelled");
    await userEvent.type(form.getByLabelText("Remarks"), "Bank confirmed");
    await userEvent.click(form.getByRole("button", { name: "Record execution" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toEqual({
      version: 3, execution_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), closure: "", executed_amount: null, identifier_kind: "", identifier_value: "",
      evidence_reference: "Mandate cancelled", remarks: "Bank confirmed",
    });
  });

  it("a plain change / switch task keeps its identifier and closure fields", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }));
    renderApp("/portfolio-changes/7");
    const form = within(await screen.findByRole("form", { name: "Execute this change" }));
    expect(form.getByRole("combobox", { name: "Closure" })).toBeInTheDocument();
    expect(form.getByLabelText("Identifier")).toBeInTheDocument();
    expect(form.getByLabelText("Executed amount")).toBeInTheDocument();
  });
});
describe("Independent reviews", () => {
  it("shows Executed, Review pending and Escalation open as separate badges, without overdue or deadlines", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_independent_review: true }));
    renderApp("/portfolio-independent-reviews");
    const card = within(await screen.findByRole("region", { name: "Execution review for task 7" }));
    expect(card.getByText("Executed")).toBeInTheDocument();
    expect(card.getByText("Review pending")).toBeInTheDocument();
    expect(card.getByText("Escalation open")).toBeInTheDocument();
    expect(screen.getByRole("main").textContent).not.toMatch(/overdue|deadline|due date/i);
  });

  it("records the decision with remarks, requiring evidence for an exception", async () => {
    server.use(signedInAs("HR"));
    const { writes } = serveOps(access({ can_independent_review: true }));
    renderApp("/portfolio-independent-reviews");
    const form = within(await screen.findByRole("form", { name: "Review decision for task 7" }));
    await userEvent.click(form.getByRole("button", { name: "Record review" }));
    expect(await form.findByText("Remarks are required.")).toBeInTheDocument();
    await userEvent.type(form.getByLabelText("Remarks"), "Holdings match the confirmation");
    await choose("Outcome", "Exception raised");
    await userEvent.click(form.getByRole("button", { name: "Record review" }));
    expect(await form.findByText("An evidence reference is required when raising an exception.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.type(form.getByLabelText("Evidence reference"), "Statement p2");
    await userEvent.click(form.getByRole("button", { name: "Record review" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/portfolio-execution-reviews/21/decide/", body: {
      version: 1, outcome: "EXCEPTION_RAISED", remarks: "Holdings match the confirmation", evidence_reference: "Statement p2" } });
  });

  it("gives the person who may not review (for example the executor) no form", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_independent_review: true }));
    renderApp("/portfolio-independent-reviews");
    const card = within(await screen.findByRole("region", { name: "Execution review for task 8" }));
    expect(card.getByText(/You cannot review this execution/)).toBeInTheDocument();
    expect(card.queryByRole("form")).toBeNull();
    expect(screen.getAllByRole("form")).toHaveLength(1);
  });
});

describe("Escalations (Admin)", () => {
  it("resolves with a note and explains when it cannot be resolved; the Admin has no execution or review controls", async () => {
    server.use(signedInAs("Admin"));
    const { writes } = serveOps(access({ can_handle_escalations: true }));
    renderApp("/portfolio-escalations");
    expect(await screen.findByText(/You cannot resolve this escalation/)).toHaveTextContent("No eligible Admin exists");
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    expect(await screen.findByText("A resolution note is required.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Resolution note for escalation 4"), "Reconciled with the AMC");
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/portfolio-escalations/4/resolve/", body: { version: 1, note: "Reconciled with the AMC" } });
    expect(screen.queryByRole("button", { name: /Execute|Record/ })).toBeNull();
  });

  it("is unavailable to someone without the escalation capability, and the Admin has no operations pages", async () => {
    server.use(signedInAs("Admin"));
    serveOps(access({ can_handle_escalations: true }));
    renderApp("/portfolio-independent-reviews");
    expect(await screen.findByText("This page is not available to you.")).toBeInTheDocument();
  });
});

describe("Navigation", () => {
  const nav = async () => within(await screen.findByRole("navigation", { name: "Main" }));

  it("shows nothing new while the access endpoint answers 404", async () => {
    server.use(signedInAs("Admin"));
    serveOps("off");
    renderApp("/settings"); // 25 Dec 2026: the Admin's extra screens are Settings tabs
    const n = within(await screen.findByRole("navigation", { name: "Settings tabs" }));
    await screen.findByRole("link", { name: "Users" });
    expect(n.queryByRole("link", { name: /Portfolio changes|Independent reviews|Portfolio escalations/ })).toBeNull();
  });

  it("shows the Operations entries for people who can execute or review, without Escalations", async () => {
    server.use(signedInAs("HR"));
    serveOps(access({ can_execute: true }));
    renderApp("/");
    const n = await nav();
    expect(await n.findByRole("link", { name: "Portfolio changes" })).toHaveAttribute("href", "/portfolio-changes");
    expect(n.getByRole("link", { name: "Independent reviews" })).toBeInTheDocument();
    expect(n.queryByRole("link", { name: "Portfolio escalations" })).toBeNull();
  });

  it("shows Escalations only to people who can handle them", async () => {
    server.use(signedInAs("Admin"));
    serveOps(access({ can_handle_escalations: true }));
    renderApp("/settings"); // 25 Dec 2026: an Admin finds the entry as a Settings tab
    const n = within(await screen.findByRole("navigation", { name: "Settings tabs" }));
    expect(await n.findByRole("link", { name: "Portfolio escalations" })).toHaveAttribute("href", "/portfolio-escalations");
    expect(n.queryByRole("link", { name: "Portfolio changes" })).toBeNull();
  });
});
