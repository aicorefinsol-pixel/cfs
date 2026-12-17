/** Client Portfolio Holdings panel (Package 2): the three states, the replacement of the visible
 * official-values table, the fallback while holdings are not served, liabilities kept apart, exact
 * decimal rendering and the response contract. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClientDetail } from "../../api/types";
import { makeMe, server } from "../../test/server";
import { renderApp } from "../../test/utils";
import {
  formatMoney, HoldingsContractError, parseHoldings, type ClientHoldings, type HoldingRow, type HoldingsBaseline,
} from "./holdingsApi";

const CLIENT = {
  id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "+919876543210", email: "", city: "Jaipur", client_type: null,
  potential: null, kyc_status: "COMPLETED", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
  onboarded_at: "2026-10-01T10:00:00Z", version: 3, pan: null, remarks: "", source_lead: null, allowed_actions: ["edit", "create_review"],
  review_due_on: null,
} as unknown as ClientDetail;

const OFFICIAL = [{ metric: "AUM", label: "Assets under management", recorded: true, state: "KNOWN", amount: "100000.00", as_of_date: "2026-10-01",
  entered_amount: null, entered_frequency: "" }];

const PRODUCT = { id: 3, code: "EXAMPLE_FUND_A", name: "Example Fund A", provider: "Example AMC", plan: "REGULAR", option: "GROWTH" };
const baseline = (over: Partial<HoldingsBaseline> = {}): HoldingsBaseline => ({ snapshot_id: 9, number: 1, kind: "INITIAL", as_of_date: "2026-11-01", verified_at: "2026-11-02T10:00:00Z", provenance: "COMPLETE", ...over });
const row = (over: Partial<HoldingRow>): HoldingRow => ({
  entry_id: 1, position_id: 1, asset_class: "INVESTMENT", product: PRODUCT, identifier_kind: "FOLIO", identifier_value: "F-1001",
  value_kind: "CURRENT_VALUE", value: "125000.00", provenance: "COMPLETE", evidence: [], ...over,
});
const ZERO_TOTALS = { investments: "0.00", liabilities: "0.00", investments_without_amount: 0, liabilities_without_amount: 0, loans_sanctioned: "0.00", loans_sanctioned_without_amount: 0 };
const VERIFIED: ClientHoldings = {
  state: "VERIFIED_HOLDINGS", baseline: baseline(),
  rows: [
    row({}),
    row({ entry_id: 2, position_id: 2, product: { ...PRODUCT, id: 4, name: "Example Fund B" }, identifier_value: "F-2002", value: null }),
    row({ entry_id: 3, position_id: 3, asset_class: "LIABILITY", identifier_kind: "LOAN", identifier_value: "LOAN-1",
      value_kind: "LOAN_OUTSTANDING", value: "75000.00" }),
  ],
  sip_mandates: [{ id: 1, product: PRODUCT, provider_key: "EXAMPLE AMC", mandate_reference: "UMRN-1", monthly_amount: "5000.00", frequency_code: "M",
    frequency_label: "Monthly", start_date: "2025-01-01", end_date: null, source_status: "LIVE" }],
  sip_monthly: [{ product: PRODUCT, monthly_amount: "5000.00", commitments: [{ source: "BASELINE_MANDATE", id: 1, amount: "5000.00", reference: "UMRN-1" }] }],
  totals: { investments: "125000.00", liabilities: "75000.00", investments_without_amount: 1, liabilities_without_amount: 0, loans_sanctioned: "0.00", loans_sanctioned_without_amount: 0 },
};

function asRm(holdings: () => Response | Promise<Response> | ReturnType<typeof HttpResponse.json>) {
  server.use(
    http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Relationship Manager"))),
    http.get("*/api/v1/clients/1/", () => HttpResponse.json(CLIENT)),
    http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json(OFFICIAL)),
    http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([{ id: 7, review_date: "2026-10-05", status: "APPROVED", decision_remarks: "", snapshot: [], capabilities: {} }])),
    http.get("*/api/v1/clients/1/holdings/", holdings as never),
  );
}
const open = async () => {
  renderApp("/clients/1");
  await userEvent.click(await screen.findByRole("tab", { name: "Portfolio & reviews" }));
};

describe("Client Portfolio Holdings panel", () => {
  it("shows the official-values table unchanged while holdings are not served (flag off: 404)", async () => {
    asRm(() => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }));
    await open();
    expect(await screen.findByRole("table", { name: "Portfolio values" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Client Portfolio Holdings" })).toBeNull();
  });

  it("also falls back when this role may not read holdings (403)", async () => {
    asRm(() => HttpResponse.json({ code: "not_allowed", message: "No.", fields: {} }, { status: 403 }));
    await open();
    expect(await screen.findByRole("table", { name: "Portfolio values" })).toBeInTheDocument();
  });

  it("BASELINE_PENDING: says pending, is explicitly not zero, shows no amount and no metric table", async () => {
    asRm(() => HttpResponse.json({ state: "BASELINE_PENDING", rows: null, baseline: null, sip_mandates: null, totals: null }));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    expect(within(panel).getByText(/not a zero balance/)).toBeInTheDocument();
    expect(within(panel).getByText("Baseline pending")).toBeInTheDocument();
    expect(panel.textContent).not.toMatch(/₹/);
    expect(screen.queryByRole("table", { name: "Portfolio values" })).toBeNull();
  });

  it("VERIFIED_ZERO: says the client holds nothing (confirmed) and shows no table", async () => {
    asRm(() => HttpResponse.json({ state: "VERIFIED_ZERO", rows: [], baseline: baseline(), sip_mandates: [], totals: ZERO_TOTALS }));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    expect(within(panel).getByText(/this client holds nothing/)).toBeInTheDocument();
    expect(within(panel).getByText("Verified zero")).toBeInTheDocument();
    expect(within(panel).queryByRole("table")).toBeNull();
    expect(screen.queryByRole("table", { name: "Portfolio values" })).toBeNull();
  });

  it("VERIFIED_HOLDINGS: replaces the metric table with product and amount, liabilities apart, reviews separate", async () => {
    asRm(() => HttpResponse.json(VERIFIED));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    expect(screen.queryByRole("table", { name: "Portfolio values" })).toBeNull(); // the visible metric table is replaced
    const investments = within(panel).getByRole("table", { name: "Verified investments" });
    expect(within(investments).getAllByRole("row")).toHaveLength(3); // header + two products
    expect(within(investments).getByText(/₹1,25,000\.00/)).toBeInTheDocument(); // exact decimals, Indian grouping
    expect(within(investments).getByText("Amount unavailable")).toBeInTheDocument(); // never zero
    expect(within(investments).queryByText(/₹0/)).toBeNull();
    expect(within(panel).queryByText(/Lot |Units|Locked/)).toBeNull(); // no lots, no units
    const liabilities = within(panel).getByRole("table", { name: "Loans outstanding" });
    expect(within(liabilities).getByText(/₹75,000\.00/)).toBeInTheDocument();
    expect(within(investments).queryByText(/LOAN-1/)).toBeNull(); // a loan is never in the investment table
    expect(within(panel).getByText(/excludes 1 without an amount/)).toBeInTheDocument();
    expect(within(panel).getByText(/A SIP contribution is not a holding/)).toBeInTheDocument();
    // Portfolio Reviews stay a separate section and list
    expect(screen.getByRole("region", { name: "Portfolio reviews" })).toBeInTheDocument();
    expect(screen.getByText("2026-10-05")).toBeInTheDocument();
  });

  it("shows one cumulative monthly SIP per product, never inside a total, and never the old mandate table", async () => {
    const commit = (id: number, amount: string | null, source: "BASELINE_MANDATE" | "EXECUTED_TASK") => ({ source, id, amount, reference: `R${id}` });
    asRm(() => HttpResponse.json({ ...VERIFIED, sip_monthly: [
      { product: PRODUCT, monthly_amount: "7000.00", commitments: [commit(1, "5000.00", "BASELINE_MANDATE"), commit(2, "2000.00", "EXECUTED_TASK")] },
      { product: { ...PRODUCT, id: 4, name: "Example Fund B" }, monthly_amount: null, commitments: [commit(3, null, "EXECUTED_TASK")] },
      { product: { ...PRODUCT, id: 8, name: "Example Fund C" }, monthly_amount: "1500.50", commitments: [commit(4, "1500.50", "BASELINE_MANDATE")] },
    ] }));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    const sip = within(within(panel).getByRole("region", { name: "Monthly SIP" }));
    const rows = sip.getAllByRole("row");
    expect(rows).toHaveLength(4); // header + three separate products
    expect(within(rows[1]).getByText("Example Fund A")).toBeInTheDocument();
    expect(within(rows[1]).getByText("₹7,000/month")).toBeInTheDocument();
    expect(within(rows[1]).getByText("2 commitments")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Amount unavailable")).toBeInTheDocument(); // never a partial total, never zero
    expect(within(rows[2]).queryByText(/₹/)).toBeNull();
    expect(within(rows[3]).getByText("₹1,500.50/month")).toBeInTheDocument();
    expect(sip.getByText(/A SIP contribution is not a holding/)).toBeInTheDocument();
    // the SIP amounts sit in none of the investment or liability sections or totals
    expect(within(panel).getByRole("region", { name: "Investments" }).textContent).not.toMatch(/month|7,000/);
    expect(within(panel).getByRole("region", { name: "Liabilities" }).textContent).not.toMatch(/month|7,000/);
    expect(within(panel).getByText(/Investments total/).textContent).toMatch(/₹1,25,000\.00/);
    expect(within(panel).queryByRole("table", { name: "SIP mandates" })).toBeNull(); // the old per-mandate table is gone
    expect(within(panel).queryByText("UMRN-1")).toBeNull();
  });

  it("treats a payload without sip_monthly as no SIP list", async () => {
    asRm(() => HttpResponse.json({ ...VERIFIED, sip_monthly: undefined }));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    expect(within(panel).queryByRole("region", { name: "Monthly SIP" })).toBeNull();
  });

  it("labels sanctioned loans apart from outstanding ones, with separate totals, all under Liabilities", async () => {
    const loan = (entry: number, kind: "LOAN_OUTSTANDING" | "LOAN_SANCTIONED", value: string | null, id: string) =>
      row({ entry_id: entry, position_id: entry, asset_class: "LIABILITY", identifier_kind: "LOAN", identifier_value: id, value_kind: kind, value });
    asRm(() => HttpResponse.json({ ...VERIFIED,
      rows: [row({}), loan(10, "LOAN_OUTSTANDING", "75000.00", "OUT-1"), loan(11, "LOAN_SANCTIONED", "2000000.00", "SAN-1"), loan(12, "LOAN_SANCTIONED", null, "SAN-2")],
      totals: { investments: "125000.00", liabilities: "75000.00", investments_without_amount: 0, liabilities_without_amount: 0,
        loans_sanctioned: "2000000.00", loans_sanctioned_without_amount: 1 } }));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    const liabilities = within(within(panel).getByRole("region", { name: "Liabilities" }));
    const out = within(liabilities.getByRole("table", { name: "Loans outstanding" }));
    const san = within(liabilities.getByRole("table", { name: "Loans sanctioned" }));
    expect(out.getByText(/OUT-1/)).toBeInTheDocument();
    expect(out.getByText("Outstanding")).toBeInTheDocument();
    expect(out.queryByText(/SAN-/)).toBeNull();
    expect(san.getAllByText("Sanctioned")).toHaveLength(2);
    expect(san.getByText(/₹20,00,000\.00/)).toBeInTheDocument();
    expect(san.getByText("Amount unavailable")).toBeInTheDocument();
    expect(san.queryByText("Outstanding")).toBeNull();
    expect(liabilities.getByText(/Loans outstanding total/).textContent).toMatch(/₹75,000\.00/);
    expect(liabilities.getByText(/Loans sanctioned total/).textContent).toMatch(/₹20,00,000\.00 — excludes 1 without an amount/);
    // never counted in the investments total or table
    const inv = within(panel).getByRole("region", { name: "Investments" });
    expect(inv.textContent).not.toMatch(/OUT-1|SAN-|20,00,000|75,000/);
  });

  it("marks incomplete historical provenance and never calls it complete", async () => {
    asRm(() => HttpResponse.json({ ...VERIFIED, baseline: baseline({ provenance: "INCOMPLETE_HISTORICAL" }),
      rows: [row({ provenance: "INCOMPLETE_HISTORICAL" })] }));
    await open();
    const panel = await screen.findByRole("region", { name: "Client Portfolio Holdings" });
    expect(within(panel).getAllByText(/incomplete provenance/i).length).toBeGreaterThanOrEqual(2); // the banner and the row
  });

  it("refuses a payload that breaks the contract and shows no amounts", async () => {
    asRm(() => HttpResponse.json({ state: "BASELINE_PENDING", rows: [], baseline: null, sip_mandates: null, totals: null }));
    await open();
    expect(await screen.findByText(/holdings response was not understood/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Client Portfolio Holdings" })).toBeNull();
  });
});

describe("holdings contract and formatting", () => {
  it("accepts the three states", () => {
    expect(parseHoldings(VERIFIED).state).toBe("VERIFIED_HOLDINGS");
    expect(parseHoldings({ state: "VERIFIED_ZERO", rows: [], baseline: baseline(), sip_mandates: [], totals: ZERO_TOTALS }).rows).toEqual([]);
    expect(parseHoldings({ state: "BASELINE_PENDING", rows: null, baseline: null, sip_mandates: null, totals: null }).rows).toBeNull();
  });
  it.each([
    [{ state: "BASELINE_PENDING", rows: [], baseline: null, totals: null }],
    [{ state: "BASELINE_PENDING", rows: null, baseline: baseline(), totals: null }],
    [{ state: "VERIFIED_ZERO", rows: null, baseline: baseline() }],
    [{ state: "VERIFIED_ZERO", rows: [row({})], baseline: baseline() }],
    [{ state: "VERIFIED_ZERO", rows: [], baseline: null }],
    [{ state: "VERIFIED_HOLDINGS", rows: null, baseline: baseline() }],
    [{ state: "SOMETHING", rows: [], baseline: null }],
    [null],
  ])("refuses %j", (payload) => {
    expect(() => parseHoldings(payload)).toThrow(HoldingsContractError);
  });
  it("formats exact decimal strings with Indian grouping and never rounds", () => {
    expect(formatMoney("1234567.50")).toBe("₹12,34,567.50");
    expect(formatMoney("600.00")).toBe("₹600.00");
    expect(formatMoney("1000")).toBe("₹1,000");
    expect(formatMoney("9007199254740993.01")).toBe("₹9,00,71,99,25,47,40,993.01"); // beyond float precision
    expect(formatMoney(null)).toBe("—");
  });
});
