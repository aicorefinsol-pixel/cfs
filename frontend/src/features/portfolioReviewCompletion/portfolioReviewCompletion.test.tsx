/** Package 4: the quarterly Portfolio Review Completion card, tracker and RM overview (report only). */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server, signedInAs, signedInAsRoles } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { QuarterTracker, QuarterUnavailable, RmSummaries, TrackerClient } from "./completionApi";
import { percentText } from "./completionApi";

vi.setConfig({ testTimeout: 60000 });

const window_ = { quarter: "2027Q1", quarter_start: "2027-01-01", window_start: "2027-01-01T00:00:00+05:30", window_end: "2027-04-01T00:00:00+05:30", state: "OPEN" as const, timezone: "Asia/Kolkata" };
const snapshot = { id: 1, source: "SCHEDULED" as const, taken_at: "2027-01-01T00:30:00+05:30", client_count: 3, digest: "d", assignment_data_status: "COMPLETE" as const, is_official: true };
const summary = (over = {}) => ({
  numerator: 1, denominator: 3, completed: 1, pending: 2, percentage: "33.3333", na_reason: "", counted_client_ids: [1],
  is_official: true, evidence_complete: true, quarter_status: "OFFICIAL_IN_PROGRESS" as const, is_final: false, stored_result: null, ...over,
});
const client = (over: Partial<TrackerClient> = {}): TrackerClient => ({
  client_id: 1, client_code: "C-1", client_name: "Asha", status: "NOT_STARTED", status_label: "Not Started", note: "",
  open_review_id: null, open_review_status: "", approved_review_id: null, approved_at: null, approvals_in_quarter: 0, ...over,
});
const tracker = (over: Partial<QuarterTracker> = {}): QuarterTracker => ({
  ...window_, available: true, rm: { id: 7, name: "Ravi RM" }, snapshot, summary: summary(), clients: [
    client({ client_id: 1, client_code: "C-1", client_name: "Asha", status: "COMPLETED", approved_review_id: 90, approved_at: "2027-02-02T10:00:00+05:30", approvals_in_quarter: 2 }),
    client({ client_id: 2, client_code: "C-2", client_name: "Bina", status: "AWAITING_ADMIN", open_review_id: 91, open_review_status: "SUBMITTED" }),
    client({ client_id: 3, client_code: "C-3", client_name: "Cyrus", status: "CORRECTION_REQUIRED", open_review_id: 92, note: "A corrected review was resubmitted and is awaiting the Admin decision." }),
  ], added_after_quarter_start: [], warnings: [], ...over,
});
const unavailable = (reason: QuarterUnavailable["reason"], message: string): QuarterUnavailable => ({ ...window_, available: false, reason, message });
const quarters = { current: "2027Q1", quarters: [
  { quarter: "2027Q1", is_official: true, quarter_status: "OFFICIAL_IN_PROGRESS" as const, state: "OPEN" as const },
  { quarter: "2026Q4", is_official: false, quarter_status: "RECONSTRUCTED_INFORMATIONAL" as const, state: "CLOSED" as const },
] };

function serveMine(body: QuarterTracker | QuarterUnavailable, seen: string[] = []) {
  server.use(
    http.get("*/api/v1/portfolio-review-completion/quarters/", () => HttpResponse.json(quarters)),
    http.get("*/api/v1/portfolio-review-completion/me/", ({ request }) => { seen.push(new URL(request.url).search); return HttpResponse.json(body); }),
    http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json({ employee: 7, employee_name: "Ravi RM", year: 2027, month: 2, period_state: "CURRENT", metrics: [], transactions: {}, open_opportunities: 0, note: "" })),
    http.get("*/api/v1/crm/dashboard/me/day/", () => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 })),
  );
}

describe("percentText", () => {
  it("shows N/A for zero eligible clients, never 0% or 100%", () => {
    expect(percentText({ percentage: null, na_reason: "NO_ELIGIBLE_CLIENTS" })).toBe("N/A (no eligible clients)");
    expect(percentText({ percentage: "33.3333", na_reason: "" })).toBe("33.33%");
  });
});

describe("Portfolio Review Completion card on My dashboard", () => {
  it("shows completed versus pending, the percentage and that it is report only", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker());
    renderApp("/crm/my-dashboard");
    const card = await screen.findByRole("region", { name: "Portfolio Review Completion" });
    expect(within(card).getByText(/1 of 3 clients completed · 33\.33%/)).toBeInTheDocument();
    expect(within(card).getByText(/2 pending/)).toBeInTheDocument();
    expect(within(card).getByText(/does not change your KRA score/)).toBeInTheDocument();
    expect(within(card).getByText("Official · in progress (not final)")).toBeInTheDocument();
    expect(within(card).queryByText(/finalized/)).toBeNull();
    expect(within(card).getByText(/2 pending so far/)).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Open quarter tracker" })).toHaveAttribute("href", "/crm/portfolio-review-completion");
  });

  it("is absent while the feature is off (404)", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json({ employee: 7, employee_name: "Ravi RM", year: 2027, month: 2, period_state: "CURRENT", metrics: [], transactions: {}, open_opportunities: 0, note: "" })));
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText("Month summary")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Portfolio Review Completion" })).toBeNull();
  });

  it("shows a clear N/A for zero eligible clients", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ summary: summary({ numerator: 0, denominator: 0, completed: 0, pending: 0, percentage: null, na_reason: "NO_ELIGIBLE_CLIENTS" }), clients: [] }));
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText("N/A (no eligible clients)")).toBeInTheDocument();
    expect(screen.queryByText(/0%|100%/)).toBeNull();
  });

  it("labels Q4 2026 informational and reconstructed", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ summary: summary({ is_official: false, quarter_status: "RECONSTRUCTED_INFORMATIONAL" }), snapshot: { ...snapshot, source: "RECONSTRUCTED", is_official: false },
      warnings: [{ code: "INFORMATIONAL_RECONSTRUCTED", message: "Q4 2026 is informational: it was reconstructed from recorded history and is not an official KRA result." }] }));
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText("Reconstructed · informational")).toBeInTheDocument();
    expect(screen.getByText(/is not an official KRA result/)).toBeInTheDocument();
  });

  it("says when the quarter-start snapshot is still pending", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(unavailable("SNAPSHOT_PENDING", "The quarter-start snapshot has not been created yet; it is built automatically."));
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText(/snapshot has not been created yet/)).toBeInTheDocument();
  });
});

describe("Quarter tracker page", () => {
  it("lists every frozen client with its workflow status and links to the review pages", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker());
    renderApp("/crm/portfolio-review-completion");
    const table = await screen.findByRole("table", { name: "Clients of the quarter" });
    expect(within(table).getByText("C-1 · Asha")).toBeInTheDocument();
    expect(within(table).getByText("Approved / Completed")).toBeInTheDocument();
    expect(within(table).getByText("Awaiting Admin")).toBeInTheDocument();
    expect(within(table).getByText("Rejected / Correction Required")).toBeInTheDocument();
    expect(within(table).getByText(/2 approvals, counted once/)).toBeInTheDocument();
    expect(within(table).getByText(/awaiting the Admin decision/)).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "View approved review" })).toHaveAttribute("href", "/clients/reviews/90");
    expect(within(table).getAllByRole("link", { name: "Open review" }).map((a) => a.getAttribute("href"))).toEqual(["/clients/reviews/91", "/clients/reviews/92"]);
    expect(screen.getByLabelText("Awaiting Admin count")).toHaveTextContent("1");
    expect(screen.getByText(/1 of 3 completed · 33\.33%/)).toBeInTheDocument();
  });

  it("switches quarter and asks the server for that quarter", async () => {
    server.use(signedInAs("Relationship Manager"));
    const seen: string[] = [];
    serveMine(tracker(), seen);
    renderApp("/crm/portfolio-review-completion");
    await screen.findByRole("table", { name: "Clients of the quarter" });
    await userEvent.click(screen.getByRole("combobox", { name: "Quarter" }));
    await userEvent.click(await screen.findByRole("option", { name: "2026Q4 · Reconstructed · informational" }));
    await vi.waitFor(() => expect(seen.some((s) => s.includes("quarter=2026Q4"))).toBe(true));
  });

  it("shows the clients added after the quarter start separately, outside the denominator", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ added_after_quarter_start: [{ client_id: 9, client_code: "C-9", client_name: "Dev", assigned_at: "2027-02-01T10:00:00+05:30", still_assigned: true, status: "NOT_STARTED", status_label: "Not Started", open_review_id: null }] }));
    renderApp("/crm/portfolio-review-completion");
    const added = await screen.findByRole("region", { name: "Added after the quarter start" });
    expect(within(added).getByText(/not counted in the denominator/)).toBeInTheDocument();
    expect(within(added).getByText("C-9 · Dev")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Clients of the quarter" })).queryByText("C-9 · Dev")).toBeNull();
  });

  it("flags incomplete historical assignment evidence", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ snapshot: { ...snapshot, assignment_data_status: "UNRESOLVED", is_official: false }, summary: summary({ is_official: false, evidence_complete: false }),
      warnings: [{ code: "ASSIGNMENT_EVIDENCE_INCOMPLETE", message: "The assignment history of some clients could not be proven at the start of the quarter.", unresolved_count: 1, reasons: { NO_ASSIGNMENT_HISTORY: 1 } }] }));
    renderApp("/crm/portfolio-review-completion");
    expect(await screen.findByText(/could not be proven at the start of the quarter/)).toBeInTheDocument();
    expect(screen.getByText(/Clients without proven history: 1/)).toBeInTheDocument();
    expect(screen.getByText(/no assignment history \(1\)/)).toBeInTheDocument();
    expect(screen.getByText("Incomplete assignment evidence")).toBeInTheDocument();
    // an RM never sees WHICH clients
    expect(screen.queryByLabelText("Unresolved clients (Admin only)")).toBeNull();
    expect(screen.queryByText(/client ids/)).toBeNull();
  });

  it("explains an unavailable quarter instead of inventing figures", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(unavailable("NOT_AVAILABLE", "No quarterly figures exist before Q4 2026: that history was never recorded."));
    renderApp("/crm/portfolio-review-completion");
    expect(await screen.findByText(/history was never recorded/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("is not available while the feature is off", async () => {
    server.use(signedInAs("Relationship Manager"));
    renderApp("/crm/portfolio-review-completion");
    expect(await screen.findByText("The quarterly tracker is not available.")).toBeInTheDocument();
  });

  it("keeps a Boss out of the client-level tracker", async () => {
    server.use(signedInAs("Boss"));
    renderApp("/crm/portfolio-review-completion");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
    server.use(signedInAs("Boss"));
    renderApp("/crm/portfolio-review-completion/7");
    expect((await screen.findAllByText("You don't have access to this page")).length).toBeGreaterThan(0);
  });
});

describe("RM dashboards overview", () => {
  const summaries = (): RmSummaries => ({
    ...window_, available: true, rms: [
      { rm: { id: 7, name: "Ravi RM" }, snapshot, summary: summary(), warnings: [] },
      { rm: { id: 8, name: "Rina RM" }, snapshot: { ...snapshot, assignment_data_status: "UNRESOLVED", is_official: false }, summary: summary({ numerator: 0, denominator: 0, completed: 0, pending: 0, percentage: null, na_reason: "NO_ELIGIBLE_CLIENTS", is_official: false, evidence_complete: false, quarter_status: "OFFICIAL_IN_PROGRESS" }), warnings: [] },
    ],
  });
  const serveOverview = () => server.use(
    http.get("*/api/v1/portfolio-review-completion/rms/", () => HttpResponse.json(summaries())),
    http.get("*/api/v1/crm/dashboard/rms/", () => HttpResponse.json([])),
  );

  it("shows one summary per RM for an Admin, with a link to the RM's tracker", async () => {
    server.use(signedInAs("Admin"));
    serveOverview();
    renderApp("/crm/rm-dashboards");
    const table = await screen.findByRole("table", { name: "Portfolio Review Completion by RM" });
    expect(within(table).getByRole("link", { name: "Ravi RM" })).toHaveAttribute("href", "/crm/portfolio-review-completion/7");
    expect(within(table).getByText("1 of 3")).toBeInTheDocument();
    expect(within(table).getByText("N/A (no eligible clients)")).toBeInTheDocument();
    expect(within(table).getByText("Incomplete assignment evidence")).toBeInTheDocument();
    // summaries carry no client identities for an Admin unless the server sends them
    expect(screen.queryByLabelText("Unresolved clients (Admin only)")).toBeNull();
  });

  it("shows the unresolved client ids to an Admin only when the server sends them", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/portfolio-review-completion/rms/", () => HttpResponse.json({ ...summaries(), unresolved_clients: [{ client_id: 55, reason: "NO_ASSIGNMENT_HISTORY" }] })),
      http.get("*/api/v1/crm/dashboard/rms/", () => HttpResponse.json([])));
    renderApp("/crm/rm-dashboards");
    expect(await screen.findByLabelText("Unresolved clients (Admin only)")).toHaveTextContent(/client ids 55/);
  });

  it("shows names without client-level links to a Boss", async () => {
    server.use(signedInAsRoles("Boss", "Admin"));
    serveOverview();
    renderApp("/crm/rm-dashboards");
    const table = await screen.findByRole("table", { name: "Portfolio Review Completion by RM" });
    expect(within(table).queryByRole("link", { name: "Ravi RM" })).toBeNull();
    expect(within(table).getByText("Ravi RM")).toBeInTheDocument();
  });

  it("is absent while the feature is off", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/crm/dashboard/rms/", () => HttpResponse.json([])));
    renderApp("/crm/rm-dashboards");
    expect(await screen.findByText("No active Relationship Managers.")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Portfolio Review Completion by RM" })).toBeNull();
  });
});

describe("Quarter status labels", () => {
  it("shows an in-progress official quarter as not final and a finalized one as finalized", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ state: "CLOSED", summary: summary({ quarter_status: "OFFICIAL_FINALIZED", is_final: true }) }));
    renderApp("/crm/my-dashboard");
    const card = await screen.findByRole("region", { name: "Portfolio Review Completion" });
    expect(within(card).getByText("Official · finalized")).toBeInTheDocument();
    expect(within(card).getByText(/2 pending ·/)).toBeInTheDocument();
  });

  it("says a closed quarter whose result is not stored yet is not finalized", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ state: "CLOSED", summary: summary({ quarter_status: "OFFICIAL_PENDING_FINALIZATION" }) }));
    renderApp("/crm/portfolio-review-completion");
    expect((await screen.findAllByText("Official · closed, result not stored yet")).length).toBeGreaterThan(0);
  });

  it("opens the tracker straight from the dashboard card (no navigation item is needed)", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker());
    renderApp("/crm/my-dashboard");
    const card = await screen.findByRole("region", { name: "Portfolio Review Completion" });
    const link = within(card).getByRole("link", { name: "Open quarter tracker" });
    expect(link).toHaveAttribute("href", "/crm/portfolio-review-completion");
    await userEvent.click(link);
    expect(await screen.findByRole("table", { name: "Clients of the quarter" })).toBeInTheDocument();
  });
});

describe("Aggregate quarter status and resolved evidence", () => {
  it("shows the aggregate status of the quarter on the RM overview and the Admin-only unresolved ids", async () => {
    const body = {
      ...window_, available: true, quarter_status: "OFFICIAL_PARTIALLY_FINALIZED" as const,
      rms: [{ rm: { id: 7, name: "Ravi RM" }, snapshot, summary: summary({ quarter_status: "OFFICIAL_FINALIZED", is_final: true }), warnings: [] },
        { rm: { id: 8, name: "Rina RM" }, snapshot, summary: summary({ quarter_status: "OFFICIAL_PENDING_FINALIZATION" }), warnings: [] }],
    };
    server.use(signedInAs("Admin"), http.get("*/api/v1/portfolio-review-completion/rms/", () => HttpResponse.json(body)),
      http.get("*/api/v1/crm/dashboard/rms/", () => HttpResponse.json([])));
    renderApp("/crm/rm-dashboards");
    const table = await screen.findByRole("table", { name: "Portfolio Review Completion by RM" });
    expect(screen.getAllByText("Official · partly finalized (some RM results pending)").length).toBeGreaterThan(0);
    expect(within(table).getByText("Official · finalized")).toBeInTheDocument();
    expect(within(table).getByText("Official · closed, result not stored yet")).toBeInTheDocument();
    expect(screen.queryByLabelText("Unresolved clients (Admin only)")).toBeNull();
  });

  it("tells an RM that resolved evidence still needs the official result, without naming any client", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveMine(tracker({ state: "CLOSED", summary: summary({ quarter_status: "OFFICIAL_PENDING_FINALIZATION" }),
      warnings: [{ code: "ASSIGNMENT_EVIDENCE_RESOLVED", message: "Every client whose assignment could not be proven was confirmed by an Admin as not eligible at the quarter start. The official figure needs a correction result.", resolved_count: 1 }] }));
    renderApp("/crm/portfolio-review-completion");
    expect(await screen.findByText(/needs a correction result/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Unresolved clients (Admin only)")).toBeNull();
  });
});
