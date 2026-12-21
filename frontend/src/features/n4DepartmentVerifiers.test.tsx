/** N4 (27 Oct 2026): department-wide verifiers. An Operations / Insurance / Loan member gets the
 * transaction (and, for Operations, KYC) screens from their department capabilities, and sees
 * actions only on rows of their own buckets; the server re-checks everything. */
import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { TransactionRow } from "../api/types";
import { makeMe, server } from "../test/server";
import { renderApp } from "../test/utils";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
  product_category: "SIP", product_category_name: "SIP", kpi_bucket: "SIP", transaction_date: "2026-10-18", amount: "5000.00",
  frequency: "MONTHLY", annualized_amount: "60000.00", external_ref: "SIP-1", description: "", status: "SUBMITTED",
  submitted_at: "2026-10-18T10:00:00Z", verified_at: null, evidence_ref: "", decision_note: "", commission_estimate: null,
  commission_credited: null, counts_for_kpi: false, version: 1 };
const INSURANCE: TransactionRow = { ...TXN, id: 4, product_category: "HEALTH_INS", product_category_name: "Health insurance",
  kpi_bucket: "INSURANCE", external_ref: "H-1" };

const operationsMember = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", {
  department_capabilities: ["department.verify_transactions", "department.verify_kyc"],
  transaction_verify_buckets: ["LUMPSUM", "NONE", "SIP"],
})));

describe("Department-wide verifiers (N4)", () => {
  it("an Operations member (no department on the login) gets Clients and Transaction verification in the menu", async () => {
    server.use(operationsMember());
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((link) => link.textContent);
    expect(labels).toEqual(["Home", "My profile", "Tasks", "My overdue cases", "Clients", "Transaction verification", "CFS Leads"]);
  });

  it("offers verification only on rows of the member's own buckets", async () => {
    server.use(operationsMember(), http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([TXN, INSURANCE]))));
    renderApp("/crm/transactions");
    const table = await screen.findByRole("table", { name: "Business transactions" });
    const sipRow = (await within(table).findByText("SIP-1")).closest("tr") as HTMLElement;
    const insRow = within(table).getByText("H-1").closest("tr") as HTMLElement;
    expect(within(sipRow).getByRole("button", { name: "Verify" })).toBeInTheDocument();
    expect(within(insRow).queryByRole("button", { name: "Verify" })).toBeNull();
  });

  it("a plain employee without department capabilities is kept out", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee"))));
    renderApp("/crm/transactions");
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
  });
});
