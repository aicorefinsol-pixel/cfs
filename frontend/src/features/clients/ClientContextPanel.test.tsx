/** Phase 3 (31 Oct 2026): the read-only Client Context panel inside the portfolio review page.
 * Recorded verified transactions by the approved classification; outflows "Not recorded" and Net
 * Flow "Unavailable" - never zero; never presented as AUM. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { FlowReport, FlowSection, FlowTransaction, PortfolioReviewDetail } from "../../api/types";
import { clientHistoryHandlers } from "../../test/clientContext";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { FLOW_NOTICE } from "./ClientContextPanel";

const TXN = (over: Partial<FlowTransaction> = {}): FlowTransaction => ({
  id: 1, client: 1, client_code: "CFS-00001", rm: 5, rm_name: "Ravi RM", category: "PMS", category_name: "PMS",
  transaction_date: "2026-10-05", amount: "250000.00", annualized_amount: "250000.00", external_ref: "PMS-REF-1",
  verified_at: "2026-10-06T10:00:00+05:30", reversed_at: null, verification_lag_days: 1, ...over,
});
const SECTION = (label: string, over: Partial<FlowSection> = {}): FlowSection => ({
  label, definition: `${label} definition.`, total: "0", count: 0, by_category: [], by_client: [], by_rm: [],
  transactions: [], transactions_truncated: false, ...over,
});
const REPORT = (over: Partial<FlowReport> = {}): FlowReport => ({
  scope: { start_date: "2025-10-31", end_date: "2026-10-31", as_of: null, client: 1, rm: null, category: null, group_by: null,
    basis: "transaction_date; status VERIFIED", rm_attribution: "the RM stored on each transaction at submission" },
  notice: FLOW_NOTICE,
  investment_inflows: SECTION("Verified investment inflows", {
    total: "350000.00", count: 2,
    by_category: [{ category: "PMS", category_name: "PMS", total: "250000.00", count: 1 }, { category: "BONDS", category_name: "Bonds", total: "100000.00", count: 1 }],
    transactions: [TXN(), TXN({ id: 2, category: "BONDS", category_name: "Bonds", amount: "100000.00", external_ref: "BOND-REF-2", transaction_date: "2026-10-08" })],
  }),
  sip_run_rate: SECTION("SIP monthly run-rate", { total: "5000.00", count: 1, monthly_run_rate_total: "5000.00",
    transactions: [TXN({ id: 3, category: "SIP", category_name: "SIP", amount: "5000.00", external_ref: "SIP-REF-3", transaction_date: "2026-10-09" })] }),
  insurance_booked: SECTION("Insurance business booked", { total: "20000.00", count: 1, premium_total: "20000.00", annualized_premium_total: "40000.00",
    transactions: [TXN({ id: 4, category: "HEALTH_INS", category_name: "Health insurance", amount: "20000.00", external_ref: "POL-4", transaction_date: "2026-10-10" })] }),
  loan_booked: SECTION("Loan business booked", { total: "700000.00", count: 1,
    transactions: [TXN({ id: 5, category: "LOAN", category_name: "Loan", amount: "700000.00", external_ref: "LOAN-5", transaction_date: "2026-10-12" })] }),
  unclassified_business: SECTION("Unclassified business"),
  outflows: { status: "NOT_RECORDED", label: "Not recorded", total: null, note: "No redemption or outflow workflow exists, so outflows are not recorded - this is not zero." },
  net_flow: { status: "UNAVAILABLE", label: "Unavailable — outflow data not recorded", value: null },
  ...over,
});

const REVIEW = {
  id: 9, client: 1, client_code: "CFS-00001", status: "SUBMITTED", review_date: "2026-10-30", notes: "", submitted_at: "2026-10-30T10:00:00Z",
  decided_at: null, decision_remarks: "", version: 2, snapshot: [], can_decide: false, revisions_count: 1, proposer_name: "Ravi RM",
  capabilities: { can_edit_draft: false, can_submit: false, can_revise: false, can_recommend: false, can_return: false, can_final_decide: false },
  official: [], portfolio_version: 7, stale: false, revisions: [], decisions: [],
} as unknown as PortfolioReviewDetail;

function serve(flows: () => Response | Promise<Response> | ReturnType<typeof HttpResponse.json>) {
  const seen: { method: string; search: string }[] = [];
  server.use(
    http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json(REVIEW)),
    ...clientHistoryHandlers(), // Phase 4: the history context reads four more scoped lists
    http.get("*/api/v1/crm/flows/", async ({ request }) => {
      seen.push({ method: request.method, search: new URL(request.url).search });
      return flows();
    }),
  );
  return seen;
}

describe("Client Context panel in the portfolio review", () => {
  it("shows the approved classification, the notice, and outflows / Net Flow as unavailable", async () => {
    server.use(signedInAs("Admin"));
    serve(() => HttpResponse.json(REPORT()));
    renderApp("/clients/reviews/9");
    const panel = await screen.findByRole("region", { name: "Client context" });
    expect(await within(panel).findByText(FLOW_NOTICE)).toBeInTheDocument();
    const inflows = await within(panel).findByRole("region", { name: "Verified investment inflows" });
    expect(inflows).toHaveTextContent("₹3,50,000");
    expect(inflows).toHaveTextContent("2 transactions");
    const byCategory = within(inflows).getByRole("table", { name: "Verified investment inflows by category" });
    expect(byCategory).toHaveTextContent("PMS");
    expect(byCategory).toHaveTextContent("₹1,00,000");
    // separate, never combined
    const sip = within(panel).getByRole("region", { name: "SIP monthly run-rate" });
    expect(sip).toHaveTextContent("₹5,000");
    expect(sip).toHaveTextContent("not cash received");
    expect(within(panel).getByRole("region", { name: "Insurance business booked" })).toHaveTextContent("annualised premium ₹40,000");
    expect(within(panel).getByRole("region", { name: "Loan business booked" })).toHaveTextContent("₹7,00,000");
    expect(inflows).not.toHaveTextContent("₹7,00,000");
    expect(inflows).not.toHaveTextContent("₹5,000");
    // outflows and Net Flow are never zero
    expect(within(panel).getByLabelText("Outflows")).toHaveTextContent("Not recorded");
    expect(within(panel).getByLabelText("Net Flow")).toHaveTextContent("Unavailable — outflow data not recorded");
    expect(panel).not.toHaveTextContent(/\bAUM\b/); // never presented as AUM
    const refs = within(panel).getByRole("table", { name: "Transaction references" });
    expect(refs).toHaveTextContent("PMS-REF-1");
    expect(refs).toHaveTextContent("LOAN-5");
  });

  it("shows empty states instead of zero values", async () => {
    server.use(signedInAs("Admin"));
    serve(() => HttpResponse.json(REPORT({
      investment_inflows: SECTION("Verified investment inflows"), sip_run_rate: SECTION("SIP monthly run-rate"),
      insurance_booked: SECTION("Insurance business booked"), loan_booked: SECTION("Loan business booked"),
    })));
    renderApp("/clients/reviews/9");
    const panel = await screen.findByRole("region", { name: "Client context" });
    expect(await within(panel).findByText("No verified investment inflows recorded in this period.")).toBeInTheDocument();
    expect(within(panel).getByText("No SIP registered in this period.")).toBeInTheDocument();
    expect(panel).not.toHaveTextContent("₹0");
    expect(within(panel).getByLabelText("Net Flow")).toHaveTextContent("Unavailable");
    expect(within(panel).queryByRole("table", { name: "Transaction references" })).toBeNull();
  });

  it("shows a loading state", async () => {
    server.use(signedInAs("Admin"));
    serve(async () => { await delay(80); return HttpResponse.json(REPORT()); });
    renderApp("/clients/reviews/9");
    expect(await screen.findByLabelText("Loading client context")).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Verified investment inflows" })).toBeInTheDocument();
  });

  it("explains a refusal calmly and shows other errors", async () => {
    server.use(signedInAs("Admin"));
    serve(() => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 }));
    renderApp("/clients/reviews/9");
    expect(await screen.findByText("Business transaction figures are not available to your role.")).toBeInTheDocument();
  });

  it("shows a server error", async () => {
    server.use(signedInAs("Admin"));
    serve(() => HttpResponse.json({ code: "server_error", message: "Something went wrong.", fields: {} }, { status: 500 }));
    renderApp("/clients/reviews/9");
    const panel = await screen.findByRole("region", { name: "Client context" });
    expect(await within(panel).findByRole("alert")).toBeInTheDocument();
  });

  it("is read-only: only GET requests, scoped to this client, and the period changes the dates", async () => {
    server.use(signedInAs("Admin"));
    const writes: string[] = [];
    server.use(http.all("*/api/v1/*", ({ request }) => { if (request.method !== "GET") writes.push(`${request.method} ${new URL(request.url).pathname}`); }));
    const seen = serve(() => HttpResponse.json(REPORT()));
    renderApp("/clients/reviews/9");
    await screen.findByRole("region", { name: "Verified investment inflows" });
    expect(seen[0].method).toBe("GET");
    const first = new URLSearchParams(seen[0].search);
    expect(first.get("client")).toBe("1");
    expect(first.get("rm")).toBeNull(); // the screen never supplies an RM
    const start12 = first.get("start_date");
    await userEvent.click(screen.getByRole("combobox", { name: "Period" }));
    await userEvent.click(await screen.findByRole("option", { name: "Last 3 months" }));
    await waitFor(() => expect(new URLSearchParams(seen[seen.length - 1].search).get("start_date")).not.toBe(start12));
    expect(writes).toEqual([]);
  });
});


describe("Redemption outflows and Net Flow (Package 4)", () => {
  const ROW = (over: Record<string, unknown> = {}) => ({
    id: 7, request: 3, client: 1, client_code: "CFS-00001", rm: 5, rm_name: "Ravi RM", category: "PMS", category_name: "PMS",
    execution_date: "2026-11-20", amount: "40000.00", reference: "UTR 9001", status: "VERIFIED",
    verified_at: "2026-11-20T10:05:00+05:30", voided_at: null, ...over,
  });

  async function panelFor(over: Partial<FlowReport>) {
    server.use(signedInAs("Admin"));
    serve(() => HttpResponse.json(REPORT(over)));
    renderApp("/clients/reviews/9");
    return screen.findByRole("region", { name: "Client context" });
  }

  it("shows a recorded period: the verified outflow, its references and Net Flow", async () => {
    const panel = await panelFor({
      outflows: {
        status: "RECORDED", label: "Recorded", note: "Verified redemptions of the period. Not portfolio valuation.",
        total: "70000.00", count: 2, recording_start: "2026-11-06",
        by_category: [{ category: "PMS", category_name: "PMS", total: "40000.00", count: 1 }, { category: "BONDS", category_name: "Bonds", total: "30000.00", count: 1 }],
        transactions: [ROW(), ROW({ id: 8, reference: "UTR 9002", category: "BONDS", category_name: "Bonds", amount: "30000.00" })],
      },
      net_flow: { status: "AVAILABLE", label: "Net Flow", value: "280000.00", inflows: "350000.00", outflows: "70000.00" },
    });
    const outflows = await within(panel).findByLabelText("Outflows");
    expect(outflows).toHaveTextContent("Recorded");
    expect(outflows).toHaveTextContent("₹70,000");
    expect(outflows).toHaveTextContent("2 verified redemptions");
    expect(outflows).toHaveTextContent("Coverage: Recorded for the whole period");
    expect(within(outflows).getByRole("table", { name: "Outflows by category" })).toHaveTextContent("₹30,000");
    const net = within(panel).getByLabelText("Net Flow");
    expect(net).toHaveTextContent("₹2,80,000");
    expect(net).toHaveTextContent("Verified investment inflows ₹3,50,000");
    expect(net).toHaveTextContent("verified redemption outflows ₹70,000");
    const refs = within(panel).getByRole("table", { name: "Redemption references" });
    expect(refs).toHaveTextContent("UTR 9001");
    expect(refs).toHaveTextContent("UTR 9002");
    expect(panel).not.toHaveTextContent(/\bAUM\b/);
  });

  it("shows a real zero for a recorded period with no redemption (not the same as not recorded)", async () => {
    const panel = await panelFor({
      outflows: { status: "RECORDED", label: "Recorded", note: "Verified redemptions of the period.", total: "0", count: 0, recording_start: "2026-11-06", transactions: [] },
      net_flow: { status: "AVAILABLE", label: "Net Flow", value: "350000.00", inflows: "350000.00", outflows: "0" },
    });
    const outflows = await within(panel).findByLabelText("Outflows");
    expect(outflows).toHaveTextContent("₹0");
    expect(outflows).toHaveTextContent("0 verified redemptions");
    expect(within(panel).queryByRole("table", { name: "Redemption references" })).not.toBeInTheDocument();
  });

  it("flags a period that crosses the recording start as partial, with an incomplete Net Flow", async () => {
    const panel = await panelFor({
      outflows: {
        status: "PARTIAL", label: "Partially recorded", total: "30000.00", count: 1, recording_start: "2026-11-06",
        note: "Outflows are recorded from 06 Nov 2026; this period starts earlier, so the outflow total and Net Flow are incomplete.",
        transactions: [ROW()],
      },
      net_flow: { status: "PARTIAL", label: "Partial — outflows recorded only from the recording start date", value: "320000.00", inflows: "350000.00", outflows: "30000.00" },
    });
    const outflows = await within(panel).findByLabelText("Outflows");
    expect(outflows).toHaveTextContent("Partially recorded");
    expect(outflows).toHaveTextContent("Coverage: Partial");
    expect(outflows).toHaveTextContent("incomplete");
    const net = within(panel).getByLabelText("Net Flow");
    expect(net).toHaveTextContent("Partial");
    expect(net).toHaveTextContent("Incomplete: redemptions before the recording start date are not in this figure.");
  });

  it("shows a period before the recording start as not recorded and Net Flow unavailable, never zero", async () => {
    const panel = await panelFor({
      outflows: {
        status: "NOT_RECORDED", label: "Not recorded", total: null, count: null, recording_start: "2026-11-06", by_category: [], by_client: [], by_rm: [],
        transactions: [], transactions_truncated: false,
        note: "Redemption outflows are recorded from 06 Nov 2026. This period ends before that, so no outflow figure exists - this is not zero.",
      },
      net_flow: { status: "UNAVAILABLE", label: "Unavailable — outflows not recorded for this period", value: null, inflows: "350000.00", outflows: null },
    });
    const outflows = await within(panel).findByLabelText("Outflows");
    expect(outflows).toHaveTextContent("Not recorded");
    expect(outflows).toHaveTextContent("Coverage: Not recorded for this period");
    expect(outflows).not.toHaveTextContent("₹0");
    const net = within(panel).getByLabelText("Net Flow");
    expect(net).toHaveTextContent("Unavailable");
    expect(net).not.toHaveTextContent("₹");
  });
});
