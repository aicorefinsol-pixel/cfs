/** Frontend coverage of the 18 Oct coordinated implementation: lead search / filters, lead
 * import, conversion, clients, completion reviews, transaction verification, retired Boss role. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { PipelineDetail, ClientDetail, ClientRow, TransactionRow } from "../api/types";
import { makeMe, server, signedInAs } from "../test/server";

// P1 (27 Oct 2026, accounts 0016): MIS verifies only through its department - an MIS Executive
// filed under Operations (department capabilities from /auth/me).
const misInOperations = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("MIS Executive", {
  department_capabilities: ["department.verify_transactions", "department.verify_kyc"],
  transaction_verify_buckets: ["LUMPSUM", "NONE", "SIP"] })));
import { renderApp } from "../test/utils";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });

describe("Lead list filters", () => {
  it("sends the search as q, the source for a source holder, and hides converted leads unless asked", async () => {
    const queries: URLSearchParams[] = [];
    server.use(signedInAs("Digital Marketing Executive"), http.get("*/api/v1/leads/", ({ request }) => {
      queries.push(new URL(request.url).searchParams);
      return HttpResponse.json(page([]));
    }));
    renderApp("/leads");
    await userEvent.type(await screen.findByLabelText(/Search name, phone or lead ID/), "Asha");
    await waitFor(() => expect(queries.at(-1)?.get("q")).toBe("Asha"));
    expect(queries.at(-1)?.get("include_converted")).toBeNull();
    await userEvent.click(screen.getByLabelText("Show converted"));
    await waitFor(() => expect(queries.at(-1)?.get("include_converted")).toBe("true"));
  });
});

describe("Lead import (DME)", () => {
  it("previews a file and imports only after confirmation", async () => {
    const calls: string[] = [];
    server.use(signedInAs("Digital Marketing Executive"),
      http.post("*/api/v1/leads/import/preview/", () => { calls.push("preview"); return HttpResponse.json({
        total: 2, counts: { OK: 1, ERROR: 1 },
        rows: [{ row: 2, status: "OK", errors: [], duplicate_of: null, name: "Asha" },
          { row: 3, status: "ERROR", errors: ["Name is required."], duplicate_of: null, name: "" }] }); }),
      http.post("*/api/v1/leads/import/commit/", () => { calls.push("commit"); return HttpResponse.json({
        total: 2, counts: { OK: 1, ERROR: 1 }, rows: [], created: [{ row: 2, lead: 9, ref: "L-000009" }] }, { status: 201 }); }));
    renderApp("/leads/import");
    const input = await screen.findByLabelText("Lead file");
    await userEvent.upload(input, new File(["Name,Mobile,Source\nAsha,9000000001,META_ADS\n"], "leads.csv", { type: "text/csv" }));
    expect(await screen.findByText("Name is required.")).toBeInTheDocument();
    expect(calls).toEqual(["preview"]);
    await userEvent.click(screen.getByRole("button", { name: "Import 1 valid lead(s)" }));
    expect(await screen.findByText(/Imported 1 lead\(s\): L-000009/)).toBeInTheDocument();
    expect(calls).toEqual(["preview", "commit"]);
  });
});

const PIPE: PipelineDetail = { id: 9, stage: "OPEN", lifecycle: "ACTIVE", kind: "DM_LEAD", allowed_outcomes: ["CONVERT", "NOT_INTERESTED"], origin: "DM_LEAD", lead_id: 7, client_id: null, name: "Asha Verma", interested_at: "2026-12-13T05:00:00Z", version: 1,
  followup_at: null, bucket: "other", last_activity_at: null, goal_planning: [], proposals: [], calls: [], events: [] };

// Dec 2026: conversion is a later step on the pipeline item (the lead page now offers Interested).
describe("Convert to client (RM, from the pipeline item)", () => {
  it("prefills from the lead, sends the version and shows the new Client ID", async () => {
    let body: Record<string, unknown> | null = null;
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/pipeline/9/", () => HttpResponse.json(PIPE)),
      http.get("*/api/v1/my-leads/7/convert-prefill/", () => HttpResponse.json({ lead: 7, lead_ref: "L-000007", version: 3, name: "Asha Verma", mobile: "9876543210", email: "", city: "Jaipur" })),
      http.get("*/api/v1/clients/choices/", () => HttpResponse.json([{ id: 1, kind: "CLIENT_TYPE", code: "HNI", label: "HNI", sort_order: 3, is_active: true }])),
      http.post("*/api/v1/my-leads/7/convert/", async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 1, client_code: "CFS-00001", name: "Asha Verma", converted_at: "2026-10-18T10:00:00Z", assigned_rm: 5, assigned_rm_name: "Ravi RM" }, { status: 201 });
      }));
    renderApp("/crm/rm-pipeline/9");
    await userEvent.click(await screen.findByRole("button", { name: "Convert to client" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Convert to client" }));
    await waitFor(() => expect(dialog.getByLabelText(/Client name/)).toHaveValue("Asha Verma"));
    await userEvent.type(dialog.getByLabelText(/PAN/), "ABCDE1234F");
    await userEvent.click(dialog.getByRole("button", { name: "Convert" }));
    expect(await dialog.findByText("CFS-00001")).toBeInTheDocument();
    expect(body).toMatchObject({ version: 3, name: "Asha Verma", mobile: "9876543210", pan: "ABCDE1234F" });
  });

  it("shows the generic duplicate message without naming the other client", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/pipeline/9/", () => HttpResponse.json(PIPE)),
      http.get("*/api/v1/my-leads/7/convert-prefill/", () => HttpResponse.json({ lead: 7, lead_ref: "L-000007", version: 3, name: "Asha", mobile: "9876543210", email: "", city: "" })),
      http.get("*/api/v1/clients/choices/", () => HttpResponse.json([])),
      http.post("*/api/v1/my-leads/7/convert/", () => HttpResponse.json({ code: "duplicate_client_mobile", message: "A client with this mobile number already exists.", fields: {} }, { status: 409 })));
    renderApp("/crm/rm-pipeline/9");
    await userEvent.click(await screen.findByRole("button", { name: "Convert to client" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Convert to client" }));
    await waitFor(() => expect(dialog.getByRole("button", { name: "Convert" })).toBeEnabled());
    await userEvent.click(dialog.getByRole("button", { name: "Convert" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("A client with this mobile number already exists.");
  });
});

const CLIENT: ClientRow = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "XXXXXX3210", email: "", city: "Jaipur",
  client_type: null, potential: null, kyc_status: "UNKNOWN", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
  onboarded_at: "2026-10-18T10:00:00Z", version: 1 };
const DETAIL: ClientDetail = { ...CLIENT, pan: "XXXXXX234F", kyc_completed_on: null, remarks: "", mobile_override: false,
  source_lead: "L-000007", allowed_actions: ["record_kyc"], review_due_on: "2027-01-18" };

describe("Clients", () => {
  it("lists clients and opens a profile with masked values for MIS, who can record KYC", async () => {
    let kyc: Record<string, unknown> | null = null;
    server.use(signedInAs("MIS Executive"),
      http.get("*/api/v1/clients/", () => HttpResponse.json(page([CLIENT]))),
      http.get("*/api/v1/clients/1/", () => HttpResponse.json(DETAIL)),
      http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json([])),
      http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])),
      http.post("*/api/v1/clients/1/kyc/", async ({ request }) => { kyc = (await request.json()) as Record<string, unknown>; return HttpResponse.json(DETAIL); }));
    renderApp("/clients");
    const table = await screen.findByRole("table", { name: "Clients" });
    expect(await within(table).findByText("CFS-00001")).toBeInTheDocument();
    expect(within(table).getByText("XXXXXX3210")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Open" }));
    expect(await screen.findByText(/XXXXXX234F/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Log activity" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Record KYC" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(kyc).toMatchObject({ status: "COMPLETED" }));
  });
});

describe("Completion reviews (manager)", () => {
  it("approves a pending request", async () => {
    let decided: Record<string, unknown> | null = null;
    server.use(signedInAs("Operations Manager"),
      http.get("*/api/v1/completion-reviews/", () => HttpResponse.json(decided ? [] : [{ id: 4, task_id: 1, task_title: "Feed Upload",
        requested_by: { id: 3, email: "rahul@example.com", full_name: "Rahul" }, requested_at: "2026-10-05T12:00:00Z",
        claimed_completed_at: "2026-10-05T10:00:00Z", reason: "Forgot", work_completed: "W", outcome: "O", remarks: "R",
        status: "PENDING", decided_at: null, decision_note: "" }])),
      http.post("*/api/v1/completion-reviews/4/decide/", async ({ request }) => { decided = (await request.json()) as Record<string, unknown>; return HttpResponse.json({}); }));
    renderApp("/completion-reviews");
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(decided).toEqual({ decision: "APPROVED", note: "" }));
    expect(await screen.findByText(/No completion reviews are waiting/)).toBeInTheDocument();
  });
});

const TXN: TransactionRow = { id: 3, client: 1, client_code: "CFS-00001", client_name: "Asha", rm: 5, rm_name: "Ravi RM",
  product_category: "SIP", product_category_name: "SIP", kpi_bucket: "SIP", transaction_date: "2026-10-18", amount: "5000.00",
  frequency: "MONTHLY", annualized_amount: "60000.00", external_ref: "SIP-1", description: "", status: "SUBMITTED",
  submitted_at: "2026-10-18T10:00:00Z", verified_at: null, evidence_ref: "", decision_note: "", commission_estimate: null,
  commission_credited: null, counts_for_kpi: false, version: 1 };

describe("Business transactions", () => {
  it("MIS verifies with an evidence reference; the RM sees their transaction but has no verify button", async () => {
    let body: Record<string, unknown> | null = null;
    server.use(misInOperations(),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([TXN]))),
      http.post("*/api/v1/crm/transactions/3/decide/", async ({ request }) => { body = (await request.json()) as Record<string, unknown>; return HttpResponse.json({ ...TXN, status: "VERIFIED" }); }));
    const { unmount } = renderApp("/crm/transactions");
    await userEvent.click(await screen.findByRole("button", { name: "Verify" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Confirm" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Evidence reference/), "RTA 18-Oct");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(body).toEqual({ version: 1, decision: "VERIFIED", evidence_ref: "RTA 18-Oct", note: "" }));
    unmount();
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([TXN]))));
    renderApp("/crm/transactions");
    // PR #10: the RM reads their own business here (no menu entry; the Insurance line and held
    // submissions are shown on this page), but never verifies.
    expect(await screen.findByText("SIP-1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verify" })).not.toBeInTheDocument();
  });
});

describe("The retired Boss role in user management", () => {
  it("offers no Boss checkbox when adding a user (it can no longer be granted)", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/admin/users");
    await userEvent.click(await screen.findByRole("button", { name: "Add user" }));
    expect(await screen.findByRole("checkbox", { name: "HR" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Boss/ })).not.toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
  });

  it("offers no Boss entry in the role filter (the server would answer 400)", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/admin/users");
    await userEvent.click(await screen.findByRole("combobox", { name: "Role" }));
    expect(await screen.findByRole("option", { name: "HR" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Boss" })).not.toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
  });
});
