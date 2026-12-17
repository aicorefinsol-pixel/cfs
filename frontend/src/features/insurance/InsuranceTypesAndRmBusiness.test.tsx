/** Requirement 3 (Life / Motor / Fire / Other with a mandatory custom type) and Requirement 4
 * (business from a Business RM onboarded into the Insurance Client Master), 3 Nov 2026. */
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { BusinessReceipt, InsuranceClient } from "./clientPolicyApi";
import { CLIENT, OPTIONS, PEOPLE, baseHandlers, capture, page, policyWith, type Captured } from "./clientPolicy.fixtures";

const TYPES = {
  ...OPTIONS,
  insurance_types: [
    { id: 31, code: "LIFE", label: "Life Insurance", requires_details: false },
    { id: 32, code: "MOTOR", label: "Motor Insurance", requires_details: false },
    { id: 33, code: "FIRE", label: "Fire Insurance", requires_details: false },
    { id: 39, code: "OTHER", label: "Other", requires_details: true },
  ],
};
const RM = { id: 77, full_name: "Anil RM", is_active: true };
const MEERA: InsuranceClient = { ...CLIENT, id: 12, name: "Meera Joshi", mobile: "+91 99887 76655", active_policy_count: 0,
  original_business_rm: RM, first_business_received_on: "2026-11-02", version: 1 };
const RECEIPT: BusinessReceipt = {
  id: 900, client: { id: 12, name: "Meera Joshi", mobile: "+91 99887 76655", is_active: true }, referring_rm: RM,
  received_on: "2026-11-02", source_transaction: { id: 501, external_ref: "LIC-1", product: "Life insurance", transaction_date: "2026-11-02" },
  company: null, insurance_type: TYPES.insurance_types[0], insurance_type_details: "", insurance_type_display: "Life Insurance",
  policy_details: "Proposal 778", version: 1, created_by_name: "Asha Verma", created_at: "2026-11-10T05:00:00Z",
  updated_by_name: "Asha Verma", updated_at: "2026-11-10T05:00:00Z",
};

function handlers() {
  // Listed first: within one server.use call the first matching handler wins.
  return [
    http.get("*/api/v1/insurance/options/", () => HttpResponse.json(TYPES)),
    http.get("*/api/v1/insurance/responsible-options/", () => HttpResponse.json([...PEOPLE, RM])),
    ...baseHandlers(),
  ];
}

async function choose(scope: HTMLElement, label: RegExp, option: string) {
  await userEvent.click(within(scope).getByRole("combobox", { name: label }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("Insurance types: Life, Motor, Fire and Other", () => {
  it("asks for the custom type only for Other, requires it, and sends it", async () => {
    const seen: Captured[] = [];
    server.use(...handlers());
    server.use(
      http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(CLIENT)),
      http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json([])),
      http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([]))),
      http.post("*/api/v1/insurance/policies/", async (info) => {
        await capture(seen)(info);
        return HttpResponse.json(policyWith({ insurance_type: TYPES.insurance_types[3], insurance_type_details: "Marine cargo", insurance_type_display: "Other: Marine cargo" }), { status: 201 });
      }),
      http.get("*/api/v1/insurance/policies/40/", () => HttpResponse.json(policyWith({ insurance_type: TYPES.insurance_types[3], insurance_type_details: "Marine cargo", insurance_type_display: "Other: Marine cargo" }))),
      http.get("*/api/v1/insurance/policies/40/history/", () => HttpResponse.json([])));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Add policy" }));
    const dialog = await screen.findByRole("dialog", { name: /New policy/ });
    await choose(dialog, /^Insurance type/, "Life Insurance");
    expect(within(dialog).queryByLabelText(/Custom insurance type/)).toBeNull();
    await choose(dialog, /^Insurance type/, "Other");
    const custom = within(dialog).getByLabelText(/Custom insurance type/);
    await choose(dialog, /^Insurance company/, "Star Health");
    await userEvent.type(within(dialog).getByLabelText(/^Policy number/), "MC-1");
    await userEvent.type(within(dialog).getByLabelText(/^Annual total premium/), "9000");
    await choose(dialog, /^Premium frequency/, "Annual");
    fireEvent.change(within(dialog).getByLabelText(/^Start date/), { target: { value: "2026-01-01" } });
    fireEvent.change(within(dialog).getByLabelText(/^Expiry date/), { target: { value: "2026-12-31" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Create policy" }));
    expect(await within(dialog).findByText("Enter the custom insurance type.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    await userEvent.type(custom, "  Marine cargo ");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create policy" }));
    expect(await screen.findByText("Star Health · Other: Marine cargo · Kavita Sharma")).toBeInTheDocument();
    expect(seen[0].body).toMatchObject({ insurance_type: 39, insurance_type_details: "Marine cargo" });
  });

  it("shows the custom type in the policy list", async () => {
    server.use(...handlers());
    server.use( http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([
      policyWith({ insurance_type: TYPES.insurance_types[3], insurance_type_details: "Shop", insurance_type_display: "Other: Shop" }),
    ]))));
    renderApp("/insurance/policies");
    const table = await screen.findByRole("table", { name: "Insurance policies" });
    expect(await within(table).findByText("Other: Shop")).toBeInTheDocument();
  });
});

// 4 Nov 2026: the "Business from RMs" screen and manual onboarding were removed. Verified
// Insurance business arrives through Business Transactions (server side); the client page shows it
// read only, with the audited correction of company, type and policy details.
describe("Business received from RMs (via Business Transactions)", () => {
  it("has no Business from RMs navigation item or screen", async () => {
    server.use(...handlers());
    server.use( http.get("*/api/v1/insurance/clients/", () => HttpResponse.json(page([MEERA]))));
    renderApp("/insurance/clients");
    const table = await screen.findByRole("table", { name: "Insurance clients" });
    expect(within(table).getByRole("columnheader", { name: "Business RM" })).toBeInTheDocument();
    expect(await within(table).findByText("Anil RM")).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Business from RMs" })).toBeNull();
    // 4 Nov 2026 (plan Part C): Insurance staff use the common Tasks and Responsibilities items.
    expect(within(nav).queryByRole("link", { name: "Insurance Tasks" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Insurance Responsibilities" })).toBeNull();
  });

  it("no longer serves the old screen", async () => {
    server.use(...handlers());
    renderApp("/insurance/rm-business");
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Business from RMs" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Record business by hand" })).toBeNull();
  });

  it("the client page has no RM business feed; client info, policies, calls and history remain", async () => {
    let receiptCalls = 0;
    server.use(...handlers());
    server.use(
      http.get("*/api/v1/insurance/clients/12/", () => HttpResponse.json(MEERA)),
      http.get("*/api/v1/insurance/clients/12/history/", () => HttpResponse.json([])),
      http.get("*/api/v1/insurance/clients/12/business-receipts/", () => { receiptCalls += 1; return HttpResponse.json([RECEIPT]); }),
      http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([policyWith({ client: { id: 12, name: "Meera Joshi", mobile: "+91 99887 76655", is_active: true } })]))));
    renderApp("/insurance/clients/12");
    expect(await screen.findByRole("heading", { name: "Policies" })).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "Policies of Meera Joshi" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Call history" })).toBeInTheDocument();
    expect(screen.getByText(/Anil RM/)).toBeInTheDocument();  // Business RM stays in the client information
    expect(screen.queryByRole("heading", { name: "Business received from RMs" })).toBeNull();
    expect(screen.queryByRole("table", { name: "Business received for Meera Joshi" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Correct business received/ })).toBeNull();
    expect(receiptCalls).toBe(0);  // the feed is not even requested
  });
});
