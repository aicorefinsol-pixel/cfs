/** Deferred-check intake and the RM's simple Insurance status. The server decides who is
 * restricted; these tests pin what each answer looks like on screen. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { MyIntakeRow, ReviewIntakeRow, TransactionRow } from "../../api/types";
import { makeMe, server, signedInAs, signedInAsRoles } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import { SubmitTransactionDialog } from "./CrmDialogs";
import { IntakeStaffingNotice } from "./IntakePanels";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const refused = () => HttpResponse.json(
  { code: "operation_unavailable", message: "This action is not available.", fields: {} }, { status: 403 });

const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
  product_category: "HEALTH_INS", product_category_name: "Health insurance", kpi_bucket: "INSURANCE", transaction_date: "2026-11-02",
  amount: "24000.00", frequency: "ANNUAL", annualized_amount: "24000.00", external_ref: "POL-1", description: "", status: "VERIFIED",
  submitted_at: "2026-11-02T10:00:00Z", verified_at: "2026-11-03T10:00:00Z", evidence_ref: "", decision_note: "",
  commission_estimate: null, commission_credited: null, counts_for_kpi: true, version: 2 };

const MINE: MyIntakeRow = { id: "00000000-0000-4000-8000-000000000001", state: "NOT_ACCEPTED", state_label: "Not accepted",
  client: 1, client_code: "CFS-00001", product_category_name: "SIP", transaction_date: "2026-11-02", amount: "5000.00",
  external_ref: "F-1", submitted_at: "2026-11-02T10:00:00Z" };

const REVIEW: ReviewIntakeRow = { id: "00000000-0000-4000-8000-000000000002", client: 1, client_code: "CFS-00001",
  client_name: "Asha", client_kyc_status: "COMPLETED", rm: 5, rm_name: "Ravi RM", submitted_by_name: "Ravi RM",
  submitted_at: "2026-11-02T10:00:00Z", product_category: "SIP", product_category_name: "SIP", kpi_bucket: "SIP",
  opportunity: null, transaction_date: "2026-11-02", amount: "5000.00", frequency: "MONTHLY",
  annualized_amount: "60000.00", external_ref: "F-9", description: "", commission_estimate: null, status: "PENDING",
  decided_by_name: null, decided_at: null, evidence_ref: "", reviewer_note: "", refusal_code: "",
  business_transaction: null, accept_blocked_reason: null, version: 1 };

const reviewer = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", {
  department_capabilities: ["department.verify_transactions"], transaction_verify_buckets: ["SIP"] })));
const transactions = (rows: TransactionRow[]) =>
  http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page(rows)));

describe("RM view of Insurance processing", () => {
  it.each([
    ["PROCESSING", "Insurance: Processing"],
    ["VERIFIED", "Insurance: Verified"],
    ["ACTION_NEEDED", "Insurance: Action Needed"],
  ] as const)("shows %s as one plain line", async (insurance_status, label) => {
    server.use(signedInAs("Relationship Manager"), transactions([{ ...TXN, insurance_status }]));
    renderApp("/crm/transactions");
    expect(await screen.findByText(label)).toBeInTheDocument();
  });

  it("shows no Insurance line for other business", async () => {
    server.use(signedInAs("Relationship Manager"), transactions([{ ...TXN, insurance_status: null }]));
    renderApp("/crm/transactions");
    expect(await screen.findByText("POL-1")).toBeInTheDocument();
    expect(screen.queryByText(/^Insurance: /)).toBeNull();
  });
});

describe("The submitter of a held submission", () => {
  it("sees only the three-state outcome, never a reason, evidence or reviewer", async () => {
    server.use(signedInAs("Relationship Manager"), transactions([]),
      http.get("*/api/v1/crm/transaction-intakes/mine/", () => HttpResponse.json(page([MINE]))),
      http.get("*/api/v1/crm/transaction-intakes/review/", refused));
    renderApp("/crm/transactions");
    const section = await screen.findByRole("region", { name: "My submissions for verification" });
    expect(await within(section).findByText("Not accepted")).toBeInTheDocument();
    expect(within(section).getAllByRole("columnheader").map((c) => c.textContent))
      .toEqual(["Date", "Client", "Product", "Amount", "Reference", "Status"]);
    expect(screen.queryByRole("region", { name: "Submissions to review" })).toBeNull();
  });

  it("is told it was received for verification, and a retry reuses the same request key", async () => {
    const bodies: Record<string, unknown>[] = [];
    let fail = true;
    server.use(signedInAsRoles("Employee", "Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json({ product_categories: [{ code: "SIP", name: "SIP", kpi_bucket: "SIP" }],
        activity_kinds: [], meeting_modes: [], iap_types: [], iap_steps: [], iap_min_attendees: 5 })),
      http.post("*/api/v1/crm/transactions/", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        if (fail) { fail = false; return HttpResponse.json({ code: "error", message: "Try again.", fields: {} }, { status: 500 }); }
        return HttpResponse.json({ id: MINE.id, message: "Received for verification" }, { status: 202 });
      }));
    const onClose = vi.fn();
    renderWithProviders(<SubmitTransactionDialog clientId={1} onClose={onClose} />);
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("combobox", { name: /Product/ }));
    await userEvent.click(await screen.findByRole("option", { name: "SIP" }));
    await userEvent.type(dialog.getByLabelText(/Monthly SIP instalment/), "5000");
    await userEvent.type(dialog.getByLabelText(/Folio/), "F-1");
    await userEvent.click(dialog.getByRole("button", { name: "Submit" }));
    expect(await dialog.findByText("Try again.")).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Submit" }));
    expect(await screen.findByText(/Received for verification\. It counts only if it is accepted/)).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(bodies).toHaveLength(2);
    expect(String(bodies[0].idempotency_key)).not.toHaveLength(0);
    expect(bodies[1].idempotency_key).toBe(bodies[0].idempotency_key);
  });
});

describe("Reviewing a held submission", () => {
  async function openReview(row: ReviewIntakeRow, bodies: unknown[] = []) {
    server.use(reviewer(), transactions([]),
      http.get("*/api/v1/crm/transaction-intakes/review/", () => HttpResponse.json(page([row]))),
      http.post(`*/api/v1/crm/transaction-intakes/${row.id}/decide/`, async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ ...row, status: "NOT_ACCEPTED", refusal_code: "DUPLICATE_REFERENCE", version: 2 });
      }));
    renderApp("/crm/transactions");
    const section = await screen.findByRole("region", { name: "Submissions to review" });
    await userEvent.click(await within(section).findByRole("button", { name: "Review" }));
    return within(await screen.findByRole("dialog"));
  }

  it("needs checked evidence and its reference to accept, and a note to refuse", async () => {
    const bodies: unknown[] = [];
    const dialog = await openReview(REVIEW, bodies);
    const accept = dialog.getByRole("button", { name: "Accept and verify" });
    const refuse = dialog.getByRole("button", { name: "Refuse" });
    expect(accept).toBeDisabled();
    expect(refuse).toBeDisabled();
    await userEvent.click(dialog.getByRole("checkbox", { name: "I checked the supporting evidence and this business is genuine" }));
    expect(accept).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Evidence reference/), "RTA 2 Nov");
    expect(accept).toBeEnabled();
    expect(refuse).toBeDisabled();
    await userEvent.click(accept);
    await waitFor(() => expect(bodies).toEqual([{ version: 1, decision: "ACCEPT", evidence_checked: true,
      evidence_ref: "RTA 2 Nov", note: "" }]));
    expect(await screen.findByText(/Not accepted\. This reference is already recorded for this product/)).toBeInTheDocument();
  });

  it("cannot accept while the server says why not", async () => {
    const dialog = await openReview({ ...REVIEW, accept_blocked_reason: "The client's KYC is not completed." });
    await userEvent.click(dialog.getByRole("checkbox"));
    await userEvent.type(dialog.getByLabelText(/Evidence reference/), "RTA");
    expect(dialog.getByText("The client's KYC is not completed.")).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Accept and verify" })).toBeDisabled();
  });

  it("warns the rules manager when no eligible reviewer exists, and stays silent when refused", async () => {
    server.use(http.get("*/api/v1/crm/transaction-intakes/staffing/", () => HttpResponse.json(
      [{ category: "LOAN", label: "Loans", eligible_reviewers: 0, pending: 2 },
        { category: "SIP", label: "SIP", eligible_reviewers: 3, pending: 1 }])));
    const view = renderWithProviders(<IntakeStaffingNotice />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Loans (2 waiting)");
    expect(alert).not.toHaveTextContent("SIP");
    view.unmount();
    let asked = false;
    server.use(http.get("*/api/v1/crm/transaction-intakes/staffing/", () => { asked = true; return refused(); }));
    const silent = renderWithProviders(<IntakeStaffingNotice />);
    await waitFor(() => expect(asked).toBe(true));
    await waitFor(() => expect(silent.queryClient.isFetching()).toBe(0));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
