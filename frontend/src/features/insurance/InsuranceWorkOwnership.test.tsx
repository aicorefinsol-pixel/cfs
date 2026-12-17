/** Insurance work: hand-over of a CRM-created record, paging of blocked items, and values the
 * server masks ("Not available") shown exactly as sent. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { TransactionRow } from "../../api/types";
import { makeMe, server, signedInAs } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import { CLIENT, page } from "./clientPolicy.fixtures";
import { IdentityLinkSection } from "./IdentityLink";

// what the server says this reader may do on the record
const OWNED = { ...CLIENT, capabilities: { view_crm_links: true, hand_over_responsibility: true } };

const insuranceUser = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Insurance", {
  insurance_access: true })));

describe("Hand over responsibility (CRM-created record)", () => {
  it("lists colleagues, needs a person and a reason, and sends the record's version", async () => {
    const sent: unknown[] = [];
    server.use(
      http.get("*/api/v1/insurance/clients/9/handover/", () => HttpResponse.json([
        { id: 31, full_name: "Meera Verifier" }, { id: 32, full_name: "Rohit Verifier" }])),
      http.post("*/api/v1/insurance/clients/9/handover/", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ version: CLIENT.version + 1 });
      }));
    renderWithProviders(<IdentityLinkSection client={OWNED} />);
    await userEvent.click(screen.getByRole("button", { name: "Hand over responsibility (CRM-created record)" }));
    const hand = await screen.findByRole("button", { name: "Hand over" });
    expect(hand).toBeDisabled();
    await userEvent.click(screen.getByRole("combobox", { name: "New responsible employee" }));
    await userEvent.click(await screen.findByRole("option", { name: "Rohit Verifier" }));
    expect(hand).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Reason for the hand-over"), "Moving to your team");
    await userEvent.click(hand);
    await waitFor(() => expect(sent).toEqual([{ version: CLIENT.version, responsible_employee: 32, reason: "Moving to your team" }]));
    // done: the form closes and the offer to hand over again is back
    expect(await screen.findByRole("button", { name: "Hand over responsibility (CRM-created record)" })).toBeInTheDocument();
  });
});

describe("CRM link controls follow the server's capabilities", () => {
  const view = (capabilities?: { view_crm_links: boolean; hand_over_responsibility: boolean }) =>
    renderWithProviders(<IdentityLinkSection client={{ ...CLIENT, capabilities }} />);
  const show = () => screen.queryByRole("button", { name: "Show CRM links (Insurance verifiers)" });
  const hand = () => screen.queryByRole("button", { name: "Hand over responsibility (CRM-created record)" });

  it("offers nothing without a capability, whatever the reader's role", () => {
    server.use(signedInAs("Admin"));
    view();
    expect(show()).toBeNull();
    expect(hand()).toBeNull();
    expect(screen.queryByRole("heading", { name: "CRM identity links" })).toBeNull();
  });

  it("offers only what the server allows", () => {
    view({ view_crm_links: true, hand_over_responsibility: false });
    expect(show()).toBeInTheDocument();
    expect(hand()).toBeNull();
  });

  it("offers the hand-over alone to an owner who may not read links", () => {
    view({ view_crm_links: false, hand_over_responsibility: true });
    expect(show()).toBeNull();
    expect(hand()).toBeInTheDocument();
  });
});

describe("Blocked items are paged", () => {
  const request = (n: number) => ({ work_item: n, waiting_days: n, records: [{ id: 100 + n, name: `Record ${n}`, version: 1,
    reviewers: [{ id: 31, full_name: "Meera Verifier" }] }] });

  it("asks for the next page and the previous page by their links", async () => {
    const asked: string[] = [];
    server.use(insuranceUser(),
      http.get("*/api/v1/insurance/work/access-requests/", ({ request: req }) => {
        const pageNo = new URL(req.url).searchParams.get("page") ?? "1";
        asked.push(pageNo);
        return HttpResponse.json(pageNo === "1"
          ? { count: 2, next: "http://x/?page=2", previous: null, results: [request(1)] }
          : { count: 2, next: null, previous: "http://x/?page=1", results: [request(2)] });
      }));
    renderApp("/insurance/work");
    // the section is re-rendered while a page loads, so every query goes through the screen
    expect(await screen.findByText("Record 1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous blocked items" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "More blocked items" }));
    expect(await screen.findByText("Record 2")).toBeInTheDocument();
    expect(screen.queryByText("Record 1")).toBeNull();
    expect(screen.getByRole("button", { name: "More blocked items" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Previous blocked items" }));
    expect(await screen.findByText("Record 1")).toBeInTheDocument();
    expect(asked.slice(0, 2)).toEqual(["1", "2"]);
  });
});

describe("Masked values", () => {
  const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
    product_category: "LIFE_INS", product_category_name: "Life insurance", kpi_bucket: "INSURANCE", transaction_date: "2026-11-02",
    amount: "24000.00", frequency: "ANNUAL", annualized_amount: "24000.00", external_ref: "LIC-1", description: "", status: "VERIFIED",
    submitted_at: "2026-11-02T10:00:00Z", verified_at: "2026-11-03T10:00:00Z", evidence_ref: "Not available", decision_note: "Not available",
    commission_estimate: null, commission_credited: null, counts_for_kpi: true, version: 2 };

  it("shows the server's 'Not available' as it is and never an evidence or reviewer note", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([TXN]))));
    renderApp("/crm/transactions");
    const table = await screen.findByRole("table", { name: "Business transactions" });
    expect(await within(table).findByText("Not available")).toBeInTheDocument();
    const row = within(table).getByText("LIC-1").closest("tr") as HTMLElement;
    expect(within(row).queryByRole("button", { name: /Verify|Reject|Reverse/ })).toBeNull();
    expect(row).not.toHaveTextContent(/RTA|Checked/);
  });

  it("shows a link record the reader cannot open without naming it", async () => {
    server.use(http.get("*/api/v1/insurance/clients/9/crm-links/", () => HttpResponse.json([{
      id: 5, work_item: 7, insurance_client: null, insurance_client_name: null, client_code: "CFS-00001", crm_transaction: 11,
      method: "EXISTING_RECORD", method_label: "Existing record", status: "ACTIVE", evidence_ref: "", note: "", can_revoke: false,
      verified_by_name: null, verified_at: null, revoked_by_name: null, revoked_at: null, revoke_reason: "" }])));
    renderWithProviders(<IdentityLinkSection client={OWNED} />);
    await userEvent.click(screen.getByRole("button", { name: "Show CRM links (Insurance verifiers)" }));
    expect(await screen.findByText(/a record outside your access/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
  });
});
