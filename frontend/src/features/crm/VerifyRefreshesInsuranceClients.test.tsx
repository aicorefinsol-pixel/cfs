/** 5 Nov 2026: verifying a business transaction marks any cached Insurance client list / detail as
 * stale, so the Insurance screens never show out-of-date client data. Verification itself links no
 * Insurance record (Dec 2026): it creates Insurance work for an independent reviewer. */
import { ThemeProvider } from "@mui/material";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { TransactionRow } from "../../api/types";
import { AuthProvider } from "../../app/AuthProvider";
import { theme } from "../../app/theme";
import { makeMe, server } from "../../test/server";
import { TransactionsPage } from "./TransactionsPage";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const verifier = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", {
  department_capabilities: ["department.verify_transactions"], transaction_verify_buckets: ["INSURANCE"] })));

const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
  product_category: "LIFE_INS", product_category_name: "Life insurance", kpi_bucket: "INSURANCE", transaction_date: "2026-11-02",
  amount: "24000.00", frequency: "ANNUAL", annualized_amount: "24000.00", external_ref: "LIC-1", description: "", status: "SUBMITTED",
  submitted_at: "2026-11-02T10:00:00Z", verified_at: null, evidence_ref: "", decision_note: "", commission_estimate: null,
  commission_credited: null, counts_for_kpi: false, version: 1 };

describe("Verifying a transaction refreshes the Insurance client list", () => {
  it.each([["Verify", "VERIFIED"], ["Reject", "REJECTED"]])("%s marks cached Insurance clients stale", async (button, decision) => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 }, mutations: { retry: false } } });
    const listKey = ["insurance", "clients", "list", { page: 1 }];
    const detailKey = ["insurance", "clients", "detail", 12];
    qc.setQueryData(listKey, page([]));
    qc.setQueryData(detailKey, { id: 12 });
    const unrelated = ["insurance", "policies", "list", { page: 1 }];
    qc.setQueryData(unrelated, page([]));
    let sent: Record<string, unknown> | null = null;
    server.use(verifier(),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([TXN]))),
      http.post("*/api/v1/crm/transactions/3/decide/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...TXN, status: decision });
      }));
    render(
      <QueryClientProvider client={qc}><ThemeProvider theme={theme}><MemoryRouter>
        <AuthProvider><TransactionsPage /></AuthProvider>
      </MemoryRouter></ThemeProvider></QueryClientProvider>);
    expect(qc.getQueryState(listKey)?.isInvalidated).toBe(false);
    await userEvent.click(await screen.findByRole("button", { name: button }));
    const dialog = within(screen.getByRole("dialog"));
    const field = decision === "VERIFIED" ? dialog.getByLabelText(/Evidence reference/) : dialog.getByRole("textbox");
    await userEvent.type(field, "Checked 05-Nov");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(sent).not.toBeNull());
    await waitFor(() => expect(qc.getQueryState(listKey)?.isInvalidated).toBe(true));
    expect(qc.getQueryState(detailKey)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(unrelated)?.isInvalidated).toBe(false);  // nothing else is touched
  });
});
