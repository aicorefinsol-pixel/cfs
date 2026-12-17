import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const e = (id: number, n: string) => ({ id, full_name: n });
const client = {
  id: 1, client_code: "LN-00001", name: "Asha Rao", mobile: "9876500001", email: "", status: "ACTIVE", status_label: "Active",
  owner: e(9, "Lena Loan"), source_employee: e(7, "Ravi Source"), prospect: 5, loan_count: 1, total_disbursed: "2500000",
  last_disbursed_on: "2026-12-01", last_loan_type: "Home loan", last_reference: "HL-1", version: 1, created_at: "",
};

describe("Loan clients", () => {
  it("lists clients with owner and source shown separately", async () => {
    server.use(signedInAs("Employee"), http.get("*/api/v1/loan-clients/", () =>
      HttpResponse.json({ count: 1, next: null, previous: null, results: [client] })));
    renderApp("/loan-clients");
    expect(await screen.findByRole("link", { name: "LN-00001" })).toBeInTheDocument();
    expect(screen.getByText("Lena Loan")).toBeInTheDocument();
    expect(screen.getByText("Ravi Source")).toBeInTheDocument();
    expect(screen.getByText(/25,00,000/)).toBeInTheDocument();
  });

  it("shows the server's refusal to a user with no Loan access", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/loan-clients/", () =>
      HttpResponse.json({ code: "permission_denied", message: "You do not have access to Loan clients.", fields: {} }, { status: 403 })));
    renderApp("/loan-clients");
    expect(await screen.findByText(/do not have access to Loan clients/)).toBeInTheDocument();
  });

  it("detail page shows loans, links back to the prospect and history", async () => {
    server.use(signedInAs("Employee"), http.get("*/api/v1/loan-clients/1/", () => HttpResponse.json({
      client, owners: [e(9, "Lena Loan")], abilities: { can_change_owner: false, can_set_status: true, can_note: true },
      loans: [{ id: 1, prospect: 5, reference: "HL-1", event_date: "2026-12-01", amount: "2500000", loan_type: "Home loan", proof_ref: "sanction.pdf",
        crm_transaction: null, source_employee: e(7, "Ravi Source"), processing_employee: e(9, "Lena Loan") }],
      history: [{ id: 1, action: "CREATED", note: "Created from disbursement evidence", changes: {}, actor_name: "Lena Loan", created_at: "2026-12-01T05:00:00Z" }],
    })));
    renderApp("/loan-clients/1");
    expect(await screen.findByRole("heading", { name: "Asha Rao" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open prospect" })).toHaveAttribute("href", "/sourcing/5");
    expect(screen.getByText(/Created from disbursement evidence/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change owner" })).not.toBeInTheDocument();
  });
});
