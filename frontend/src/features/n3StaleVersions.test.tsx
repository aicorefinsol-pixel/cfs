/** N3 (27 Oct 2026): client and portfolio-review writes send the version the screen showed; a
 * stale one (409) is explained and the record reloads, so a retry uses the fresh version. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClientDetail, PortfolioReviewDetail } from "../api/types";
import { clientHistoryHandlers } from "../test/clientContext";
import { server, signedInAs } from "../test/server";
import { renderApp } from "../test/utils";

const DETAIL: ClientDetail = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "XXXXXX3210", email: "", city: "Jaipur",
  client_type: null, potential: null, kyc_status: "PENDING", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
  onboarded_at: "2026-10-18T10:00:00Z", version: 4, pan: "XXXXXX234F", kyc_completed_on: null, remarks: "", mobile_override: false,
  source_lead: "L-000007", allowed_actions: ["record_kyc"], review_due_on: "2027-01-18" };
const CONFLICT = { code: "version_conflict", message: "This record changed since you opened it. Reload and try again.", fields: {} };

describe("Stale versions (N3)", () => {
  it("KYC sends the client's version; a 409 is shown and the client reloads with its new version", async () => {
    const bodies: Record<string, unknown>[] = [];
    let gets = 0;
    server.use(signedInAs("MIS Executive"),
      http.get("*/api/v1/clients/1/", () => { gets += 1; return HttpResponse.json(gets === 1 ? DETAIL : { ...DETAIL, version: 5 }); }),
      http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json([])),
      http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])),
      http.post("*/api/v1/clients/1/kyc/", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        return body.version === 4 ? HttpResponse.json(CONFLICT, { status: 409 }) : HttpResponse.json({ ...DETAIL, version: 6 });
      }));
    renderApp("/clients/1");
    await userEvent.click(await screen.findByRole("button", { name: "Record KYC" }));
    const dialog = within(screen.getByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByText(CONFLICT.message)).toBeInTheDocument();
    await waitFor(() => expect(gets).toBeGreaterThan(1));
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(bodies.map((b) => b.version)).toEqual([4, 5]));
  });

  it("a portfolio-review decision sends the review's version", async () => {
    // Release B (30 Oct 2026): the Admin accepts a SUBMITTED review on the review page and
    // needs a reason.
    const REVIEW: PortfolioReviewDetail = { id: 9, client: 1, client_code: "CFS-00001", status: "SUBMITTED", review_date: "2026-10-20",
      notes: "", submitted_at: "2026-10-20T10:00:00Z", decided_at: null, decision_remarks: "", version: 2, snapshot: [], can_decide: true,
      revisions_count: 1, proposer_name: "Ravi RM",
      capabilities: { can_edit_draft: false, can_submit: false, can_revise: false, can_recommend: false, can_return: true, can_final_decide: true, can_accept: true },
      official: [], portfolio_version: 4, stale: false, revisions: [], decisions: [] };
    let body: Record<string, unknown> | null = null;
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json(REVIEW)),
      ...clientHistoryHandlers(), // Phase 4: the history context reads four more scoped lists
      http.get("*/api/v1/crm/flows/", () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 })), // Phase 3 Client Context panel
      http.post("*/api/v1/clients/reviews/9/decide/", async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...REVIEW, status: "APPROVED", version: 3 });
      }));
    renderApp("/clients/reviews/9");
    await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Reason for accepting/), "Matches the CAS");
    await userEvent.click(dialog.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(body).toEqual({ version: 2, decision: "APPROVED", remarks: "Matches the CAS" }));
  });
});
