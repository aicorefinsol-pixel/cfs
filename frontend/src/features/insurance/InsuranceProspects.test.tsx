import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { InsuranceOptions, ProspectDetail, ProspectEvent, ProspectRow } from "../../api/types";
import { makeMe, server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { premiumLooksValid } from "./labels";

const page = <T,>(results: T[], count = results.length) => ({ count, next: null, previous: null, results });

const OPTIONS: InsuranceOptions = {
  insurance_types: [
    { id: 11, code: "TERM_LIFE", label: "Term Life", requires_details: false },
    { id: 19, code: "OTHER", label: "Other", requires_details: true },
  ],
  source_categories: [
    { id: 21, code: "REFERRAL", label: "Client referral", requires_details: false },
    { id: 29, code: "OTHER", label: "Other", requires_details: true },
  ],
  statuses: [{ code: "NEW", label: "New" }],
};

const ROW: ProspectRow = {
  id: 7, serial: "IP-000007", name: "Kavita Sharma",
  insurance_type: OPTIONS.insurance_types[0], insurance_type_details: "",
  source_category: OPTIONS.source_categories[0], estimated_premium: "25000.00",
  status: "NEW", status_label: "New", responsible_employee: null, version: 1,
  created_at: "2026-10-23T05:00:00Z", updated_at: "2026-10-23T05:00:00Z",
};
const DETAIL: ProspectDetail = {
  ...ROW, source_details: "Mr. Jain", estimated_premium_input: "25,000",
  initial_remarks: "Wants cover before March.", created_by_name: "Asha Verma", updated_by_name: "Asha Verma",
};
const HISTORY: ProspectEvent[] = [
  { id: 1, kind: "CREATED", kind_label: "Created", old_status: null, new_status: "NEW", changes: {}, actor_name: "Asha Verma", created_at: "2026-10-23T05:00:00Z" },
  { id: 2, kind: "STATUS_CHANGED", kind_label: "Status changed", old_status: "NEW", new_status: "CONTACTED", changes: {}, actor_name: "Ravi Kumar", created_at: "2026-10-23T06:00:00Z" },
  { id: 3, kind: "DETAILS_UPDATED", kind_label: "Details updated", old_status: null, new_status: null,
    changes: { fields: { estimated_premium: { old: "25000.00", new: "30000.00" } } }, actor_name: "Ravi Kumar", created_at: "2026-10-23T07:00:00Z" },
];

function qualified() {
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Insurance", {
    roles: ["Employee", "Insurance"],
    permissions: ["insurance.access_prospects", "tasks.assign", "tasks.create_task"],
    insurance_access: true,
  })));
}

function insuranceHandlers(list: ProspectRow[] = [ROW], seen: URL[] = []) {
  return [
    qualified(),
    http.get("*/api/v1/insurance/options/", () => HttpResponse.json(OPTIONS)),
    http.get("*/api/v1/insurance/responsible-options/", () => HttpResponse.json([{ id: 5, full_name: "Neha INS", is_active: true }])),
    http.get("*/api/v1/insurance/prospects/", ({ request }) => { seen.push(new URL(request.url)); return HttpResponse.json(page(list)); }),
    http.get("*/api/v1/insurance/prospects/7/", () => HttpResponse.json(DETAIL)),
    http.get("*/api/v1/insurance/prospects/7/history/", () => HttpResponse.json(HISTORY)),
    http.get("*/api/v1/insurance/prospects/7/contacts/", () => HttpResponse.json([])),
  ];
}

describe("Insurance prospects: access", () => {
  it("refuses the Insurance role alone when the server says access is not granted", async () => {
    server.use(signedInAs("Insurance"));
    renderApp("/insurance/prospects/7");
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
  });
});

describe("Insurance prospects: detail and edit", () => {
  it("shows details and the status history with old and new status", async () => {
    server.use(...insuranceHandlers());
    renderApp("/insurance/prospects/7");
    expect(await screen.findByRole("heading", { name: /IP-000007 · Kavita Sharma/ })).toBeInTheDocument();
    expect(screen.getByText("Wants cover before March.")).toBeInTheDocument();
    const history = await screen.findByRole("list", { name: "Prospect history" });
    expect(within(history).getByText(/Status changed from/)).toHaveTextContent("Status changed from New to Contacted.");
    expect(within(history).getByText(/Estimated premium: ₹25,000 → ₹30,000/)).toBeInTheDocument();
    expect(within(history).getByText(/Created with status/)).toBeInTheDocument();
  });

  it("sends only the changed fields with the loaded version, and explains a version conflict", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(...insuranceHandlers(), http.patch("*/api/v1/insurance/prospects/7/", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ code: "version_conflict", message: "This prospect was changed by someone else. Reload and try again.", fields: {} }, { status: 409 });
    }));
    renderApp("/insurance/prospects/7");
    await userEvent.click(await screen.findByRole("button", { name: "Edit prospect" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit IP-000007" });
    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Status/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Interested" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText(/changed by someone else/)).toBeInTheDocument();
    expect(bodies[0]).toEqual({ version: 1, status: "INTERESTED" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Reload latest version" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

// The SAME lists as backend/apps/insurance/tests/test_premium.py, so screen and server agree.
const PREMIUM_VALID = ["", "25000", "0", "25000.5", "25,000", "123,456.78", "1,234,567", "1,23,456.78", "12,34,567",
  "1,00,00,000", "12,345", "Rs. 40,000", "Rs40000", "rs 40,000", "INR 500", "\u20b9 9,999.9", "\u20b91,25,000",
  "  25,000  ", "999,999,999,999.99"];
const PREMIUM_INVALID = ["2.5 lakh", "25k", "-100", "+100", "1e5", "1E5", "12.345", "123,45", "1,2,3", "1,234,56",
  "1,0000", ",100", "100,", "1,,000", "25 000", "25.", ".5", "Rs", "\u20b9", "abc", "1,23,45,6789", "12,3456",
  "1000000000000", "Rs..100", "USD 100", "25,000 INR", "1_000", "NaN", "Infinity", "100\n0",
  "\u0662\u0665\u0660\u0660\u0660", "\uff12\uff15\uff10\uff10\uff10", "x".repeat(65)];

describe("premium rule (mirrors the server)", () => {
  it.each(PREMIUM_VALID)("accepts %j", (text) => expect(premiumLooksValid(text)).toBe(true));
  it.each(PREMIUM_INVALID)("refuses %j", (text) => expect(premiumLooksValid(text)).toBe(false));
});
