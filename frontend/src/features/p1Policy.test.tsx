/** P1 (27 Oct 2026): the KYC gate at verification is shown on the transactions screen (the
 * server refuses it too), and the reviewer sees the interim R12 mode next to the VERIFIED_ONLY
 * shadow comparison. */
import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KraGovernance, TransactionRow } from "../api/types";
import { makeMe, server, signedInAs } from "../test/server";
import { renderApp, renderWithProviders } from "../test/utils";
import { GovernancePanel } from "./performance/GovernancePanel";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
  product_category: "SIP", product_category_name: "SIP", kpi_bucket: "SIP", transaction_date: "2026-10-18", amount: "5000.00",
  frequency: "MONTHLY", annualized_amount: "60000.00", external_ref: "SIP-1", description: "", status: "SUBMITTED",
  submitted_at: "2026-10-18T10:00:00Z", verified_at: null, evidence_ref: "", decision_note: "", commission_estimate: null,
  commission_credited: null, counts_for_kpi: false, version: 1, client_kyc_status: "PENDING",
  verify_blocked_reason: "This client's KYC is not verified yet, so this step is not allowed." };

describe("KYC gate at verification (P1)", () => {
  it("disables Verify while the client's KYC is pending but keeps Reject", async () => {
    server.use(
      http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", {
        department_capabilities: ["department.verify_transactions"], transaction_verify_buckets: ["LUMPSUM", "NONE", "SIP"] }))),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([TXN, { ...TXN, id: 4, external_ref: "SIP-2", client_kyc_status: "COMPLETED", verify_blocked_reason: null }]))),
    );
    renderApp("/crm/transactions");
    const table = await screen.findByRole("table", { name: "Business transactions" });
    const blocked = (await within(table).findByText("SIP-1")).closest("tr") as HTMLElement;
    expect(within(blocked).getByRole("button", { name: "Verify" })).toBeDisabled();
    expect(within(blocked).getByText("KYC pending")).toBeInTheDocument();
    expect(within(blocked).getByRole("button", { name: "Reject" })).toBeEnabled();
    const open = within(table).getByText("SIP-2").closest("tr") as HTMLElement;
    expect(within(open).getByRole("button", { name: "Verify" })).toBeEnabled();
  });
});

describe("R12 shadow comparison (P1)", () => {
  it("shows the interim count next to the VERIFIED_ONLY shadow", async () => {
    const body: KraGovernance = { status: "UNDER_REVIEW", pending_items: [], post_finalize_changes: [],
      source_changes: { checked: true, reason: "", changes: [] },
      r12_shadow: { component: "R12 IAPs", mode: "EXCLUDE_REJECTED", count: 3, verified_only_count: 1, difference: -2, not_counted_under_verified_only: [8, 9] } };
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/months/7/governance/", () => HttpResponse.json(body)));
    renderWithProviders(<GovernancePanel monthId={7} />);
    expect(await screen.findByText(/R12 IAPs: 3 counted \(exclude rejected\); if only HR-verified sessions counted it would be 1/)).toBeInTheDocument();
    expect(screen.getByText(/\(-2\)\. Shadow comparison only\./)).toBeInTheDocument();
  });

  it("P6: shows the review date and that the mode never switches by itself", async () => {
    const body: KraGovernance = { status: "UNDER_REVIEW", pending_items: [], post_finalize_changes: [],
      source_changes: { checked: true, reason: "", changes: [] },
      r12_shadow: { component: "R12 IAPs", mode: "EXCLUDE_REJECTED", count: 2, verified_only_count: 2, difference: 0,
        not_counted_under_verified_only: [], review_due_on: "2026-11-30" } };
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/months/7/governance/", () => HttpResponse.json(body)));
    renderWithProviders(<GovernancePanel monthId={7} />);
    expect(await screen.findByText(/Review due 30 Nov 2026\. A mode switch needs Admin\/Boss approval and a documented impact review; finalized months are never recalculated\./))
      .toBeInTheDocument();
  });
});
