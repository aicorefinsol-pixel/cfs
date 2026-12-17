/** Phase 4 (31 Oct 2026): the read-only client history inside the portfolio review. Approved value
 * history, previous reviews, recent activity and open opportunities - each with its own loading,
 * empty, error and 403 state; GET requests only; the Phase 3 transaction panel stays. */
import { screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ActivityContextRow, OpportunityRow, PortfolioChangeRow, PortfolioReviewDetail, ReviewHistoryRow } from "../../api/types";
import { formatBusinessDate } from "../../components/DateTimeText";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { CONTEXT_BANNER } from "./ClientHistoryContext";

const REVIEW = {
  id: 9, client: 1, client_code: "CFS-00001", status: "SUBMITTED", review_date: "2026-10-30", notes: "", submitted_at: "2026-10-30T10:00:00Z",
  decided_at: null, decision_remarks: "", version: 2, snapshot: [], can_decide: false, revisions_count: 1, proposer_name: "Ravi RM",
  capabilities: { can_edit_draft: false, can_submit: false, can_revise: false, can_recommend: false, can_return: false, can_final_decide: false },
  official: [], portfolio_version: 7, stale: false, revisions: [], decisions: [],
} as unknown as PortfolioReviewDetail;
const page = <T,>(results: T[], count = results.length) => ({ count, next: null, previous: null, results });
const CHANGE = (over: Partial<PortfolioChangeRow> = {}): PortfolioChangeRow => ({
  id: 1, metric: "AUM", old_state: "KNOWN", old_amount: "50000.00", old_as_of_date: "2026-08-01", new_state: "KNOWN", new_amount: "75000.00",
  new_as_of_date: "2026-09-15", new_source_amount: null, new_source_frequency: "", reason: "Statement received", actor: "Asha Admin",
  created_at: "2026-09-16T10:00:00Z", ...over,
});
const PAST = (over: Partial<ReviewHistoryRow> = {}): ReviewHistoryRow => ({
  id: 4, status: "APPROVED", review_date: "2026-07-10", submitted_at: "2026-07-10T09:00:00Z", decided_at: "2026-07-12T09:00:00Z",
  decision_remarks: "Checked against the CAS", proposer_name: "Ravi RM", decided_by_name: "Asha Admin", revisions_count: 1, ...over,
});
const ACTIVITY = (over: Partial<ActivityContextRow> = {}): ActivityContextRow => ({
  id: 1, kind_name: "Meeting", is_meeting: true, mode: "IN_PERSON", occurred_at: "2026-10-20T11:00:00Z", purpose: "Annual review",
  outcome: "Agreed to increase SIP", rm: 5, rm_name: "Ravi RM", corrected: false, ...over,
});
const OPP = (over: Partial<OpportunityRow> = {}): OpportunityRow => ({
  id: 1, rm: 5, rm_name: "Ravi RM", client: 1, client_code: "CFS-00001", lead: null, lead_ref: null, product_category: "SIP",
  product_category_name: "SIP", potential_value: "10000.00", expected_close: "2026-12-15", stage: "OPEN", notes: "PRIVATE-OPP-NOTE",
  opened_at: "2026-10-01T10:00:00Z", last_activity_at: null, closed_at: null, close_reason: "", version: 1, ...over,
} as unknown as OpportunityRow);

type Overrides = Partial<{
  changes: () => Response | Promise<Response>; reviews: () => Response | Promise<Response>;
  activities: () => Response | Promise<Response>; opportunities: () => Response | Promise<Response>;
}>;
function serve(over: Overrides = {}) {
  const seen: { method: string; path: string; search: string }[] = [];
  const log = (request: Request) => seen.push({ method: request.method, path: new URL(request.url).pathname, search: new URL(request.url).search });
  server.use(
    http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json(REVIEW)),
    http.get("*/api/v1/crm/flows/", () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 })),
    http.get("*/api/v1/clients/1/portfolio/changes/", ({ request }) => { log(request); return (over.changes ?? (() => HttpResponse.json([CHANGE()])))(); }),
    http.get("*/api/v1/clients/1/reviews/", ({ request }) => {
      log(request);
      return (over.reviews ?? (() => HttpResponse.json([PAST({ id: 9, review_date: "2026-10-30", status: "SUBMITTED" }), PAST()])))();
    }),
    http.get("*/api/v1/crm/activities/", ({ request }) => { log(request); return (over.activities ?? (() => HttpResponse.json(page([ACTIVITY()]))))(); }),
    http.get("*/api/v1/crm/opportunities/", ({ request }) => { log(request); return (over.opportunities ?? (() => HttpResponse.json(page([OPP()]))))(); }),
  );
  return seen;
}
const region = async () => within(await screen.findByRole("region", { name: "Client history context" }));

describe("Client history context in the portfolio review", () => {
  it("shows approved value history, past reviews (not this one), recent activity and open opportunities", async () => {
    server.use(signedInAs("Admin"));
    serve();
    renderApp("/clients/reviews/9");
    const ctx = await region();
    expect(ctx.getByText(CONTEXT_BANNER)).toBeInTheDocument();
    const changes = await ctx.findByRole("table", { name: "Approved value history" });
    expect(changes).toHaveTextContent("AUM");
    expect(changes).toHaveTextContent(formatBusinessDate("2026-09-15"));
    expect(changes).toHaveTextContent("₹50,000 → ₹75,000");
    expect(changes).toHaveTextContent("Statement received");
    expect(changes).toHaveTextContent("Asha Admin");
    const past = await ctx.findByRole("table", { name: "Previous reviews" });
    expect(past).toHaveTextContent(formatBusinessDate("2026-07-10"));
    expect(past).toHaveTextContent("Accepted");
    expect(past).toHaveTextContent("Checked against the CAS");
    expect(past).not.toHaveTextContent(formatBusinessDate("2026-10-30")); // the review being read is not "previous"
    expect(within(past).getByRole("link", { name: formatBusinessDate("2026-07-10") })).toHaveAttribute("href", "/clients/reviews/4");
    const act = await ctx.findByRole("table", { name: "Recent activity" });
    expect(act).toHaveTextContent("Meeting (in person)");
    expect(act).toHaveTextContent("Annual review");
    expect(act).toHaveTextContent("Agreed to increase SIP");
    const opps = await ctx.findByRole("table", { name: "Open opportunities" });
    expect(opps).toHaveTextContent("₹10,000");
    expect(opps).toHaveTextContent(formatBusinessDate("2026-12-15"));
    expect(opps).toHaveTextContent("No activity logged");
    expect(opps).not.toHaveTextContent("PRIVATE-OPP-NOTE"); // free text is not shown
  });

  it("asks only for what it shows, with GET requests only", async () => {
    server.use(signedInAs("Admin"));
    const writes: string[] = [];
    server.use(http.all("*/api/v1/*", ({ request }) => { if (request.method !== "GET") writes.push(`${request.method} ${new URL(request.url).pathname}`); }));
    const seen = serve();
    renderApp("/clients/reviews/9");
    await screen.findByRole("table", { name: "Open opportunities" });
    const by = (path: string) => new URLSearchParams(seen.find((s) => s.path === path)?.search);
    expect(by("/api/v1/clients/1/portfolio/changes/").get("limit")).toBe("50");
    expect(by("/api/v1/clients/1/reviews/").get("summary")).toBe("1");
    expect(by("/api/v1/clients/1/reviews/").get("limit")).toBe("11");
    expect(by("/api/v1/crm/activities/").get("context")).toBe("1");
    expect(by("/api/v1/crm/activities/").get("page_size")).toBe("10");
    expect(by("/api/v1/crm/activities/").get("client")).toBe("1");
    expect(by("/api/v1/crm/opportunities/").get("stage")).toBe("OPEN");
    expect(by("/api/v1/crm/activities/").get("rm")).toBeNull(); // the screen never supplies an RM
    expect(seen.every((s) => s.method === "GET")).toBe(true);
    expect(writes).toEqual([]);
  });

  it("shows an empty state for each section instead of inventing values", async () => {
    server.use(signedInAs("Admin"));
    serve({
      changes: () => HttpResponse.json([]), reviews: () => HttpResponse.json([PAST({ id: 9 })]),
      activities: () => HttpResponse.json(page([])), opportunities: () => HttpResponse.json(page([])),
    });
    renderApp("/clients/reviews/9");
    const ctx = await region();
    expect(await ctx.findByText("No approved value changes are recorded for this client yet.")).toBeInTheDocument();
    expect(await ctx.findByText("No earlier portfolio reviews for this client.")).toBeInTheDocument();
    expect(await ctx.findByText("No activity is recorded for this client.")).toBeInTheDocument();
    expect(await ctx.findByText("No open opportunities for this client.")).toBeInTheDocument();
    expect(ctx.queryByRole("table")).toBeNull();
  });

  it("keeps the sections independent: one 403, one error and one slow section do not affect the others", async () => {
    server.use(signedInAs("Admin"));
    serve({
      changes: () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 }),
      reviews: () => HttpResponse.json({ code: "server_error", message: "Something went wrong.", fields: {} }, { status: 500 }),
      activities: async () => { await delay(120); return HttpResponse.json(page([ACTIVITY()])); },
    });
    renderApp("/clients/reviews/9");
    const ctx = await region();
    expect(await ctx.findByLabelText("Loading Recent activity")).toBeInTheDocument();
    expect(await ctx.findByRole("table", { name: "Open opportunities" })).toBeInTheDocument(); // loaded meanwhile
    const values = within(ctx.getByRole("region", { name: "Approved value history" }));
    expect(values.getByText("This information is not available to your role.")).toBeInTheDocument();
    const reviews = within(ctx.getByRole("region", { name: "Previous reviews" }));
    expect(reviews.getByRole("alert")).toBeInTheDocument();
    expect(await ctx.findByRole("table", { name: "Recent activity" })).toBeInTheDocument();
  });

  it("says what an RM sees is credited to them, and says nothing of the kind to an Admin", async () => {
    server.use(signedInAs("Relationship Manager"));
    serve();
    renderApp("/clients/reviews/9");
    const rm = await region();
    expect(await rm.findAllByText(/Shows only what is credited to you\./)).toHaveLength(2);
  });

  it("does not add the scope note for a role that sees all activity", async () => {
    server.use(signedInAs("Admin"));
    serve();
    renderApp("/clients/reviews/9");
    const admin = await region();
    await admin.findByRole("table", { name: "Open opportunities" });
    expect(admin.queryByText(/Shows only what is credited to you\./)).toBeNull();
  });

  it("shows how many open opportunities exist when more than the page", async () => {
    server.use(signedInAs("Admin"));
    serve({ opportunities: () => HttpResponse.json(page([OPP(), OPP({ id: 2 })], 14)) });
    renderApp("/clients/reviews/9");
    expect(await (await region()).findByText("Showing 2 of 14.")).toBeInTheDocument();
  });

  it("keeps the Phase 3 transaction panel in place, after the history", async () => {
    server.use(signedInAs("Admin"));
    serve();
    renderApp("/clients/reviews/9");
    const history = await screen.findByRole("region", { name: "Client history context" });
    const panel = await screen.findByRole("region", { name: "Client context" });
    expect(history.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await waitFor(() => expect(within(panel).getByText("Business transaction figures are not available to your role.")).toBeInTheDocument());
  });
});
