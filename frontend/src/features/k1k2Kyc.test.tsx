/** K1 + K2 (28 Oct 2026). K1: the "Record KYC" action follows the server (Operations only; never
 * Admin). K2: an RM sees why business cannot be submitted while the client's KYC is not completed,
 * the 409 is explained if KYC changes after the page loaded, and the default date is IST. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ClientDetail } from "../api/types";
import { server, signedInAs, signedInAsRoles } from "../test/server";
import { renderApp } from "../test/utils";

const BLOCKED = "This client's KYC is not verified yet, so new business cannot be submitted. Ask the Operations team to verify the client's KYC; you can submit business once it is completed.";
const DETAIL: ClientDetail = {
  id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "98765 43210", email: "", city: "Jaipur",
  client_type: null, potential: null, kyc_status: "COMPLETED", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
  onboarded_at: "2026-10-18T10:00:00Z", version: 4, pan: null, kyc_completed_on: "2026-10-20", remarks: "", mobile_override: false,
  source_lead: "L-000007", allowed_actions: ["edit", "update_portfolio", "create_review"], review_due_on: "2027-01-18",
  submit_blocked_reason: null
};
const OPTIONS = {
  product_categories: [{ code: "SIP", name: "SIP", kpi_bucket: "SIP" }], activity_kinds: [], meeting_modes: [],
  iap_types: [], iap_steps: [], iap_min_attendees: 5
};
const RM = () => signedInAsRoles("Employee", "Relationship Manager");

function serveClient(detail: (n: number) => ClientDetail) {
  let gets = 0;
  server.use(
    http.get("*/api/v1/clients/1/", () => { gets += 1; return HttpResponse.json(detail(gets)); }),
    http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json([])),
    http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])),
    http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)));
  return () => gets;
}

describe("K1: Record KYC follows the server", () => {
  it("is not offered to an Admin (the server no longer lists record_kyc)", async () => {
    server.use(signedInAs("Admin"));
    serveClient(() => ({
      ...DETAIL, kyc_status: "PENDING", kyc_completed_on: null,
      allowed_actions: ["edit", "update_portfolio", "create_review", "reassign", "deactivate"]
    }));
    renderApp("/clients/1");
    expect(await screen.findByRole("button", { name: "Reassign" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Record KYC" })).not.toBeInTheDocument();
  });
});

describe("K2: business is submitted as a Business Lead (8 Dec 2026 correction of the 28 Oct rule)", () => {
  // The standalone CRM transaction is no longer created from the client profile. The lead is created first; the
  // financial transaction is recorded or linked later at its real stage, and THAT step still waits for a verified KYC.
  it("keeps Submit business available and shows the KYC reason as information, not as a block", async () => {
    server.use(RM());
    serveClient(() => ({ ...DETAIL, kyc_status: "PENDING", kyc_completed_on: null, submit_blocked_reason: BLOCKED }));
    renderApp("/clients/1");
    const button = await screen.findByRole("button", { name: "Submit business" });
    expect(button).toBeEnabled();
    expect(screen.getByText(new RegExp(BLOCKED.slice(0, 40)))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Log activity" })).toBeEnabled(); // CRM activity is not gated
  });

  it("opens the lead form prefilled with the client, creates a LEAD (never a standalone transaction) and opens it", async () => {
    server.use(RM());
    serveClient(() => DETAIL);
    const leads: Record<string, unknown>[] = [];
    let transactionPosts = 0;
    server.use(
      http.get("*/api/v1/sourcing/insurance-types/", () => HttpResponse.json({ insurance_types: [{ id: 1, code: "TERM", label: "Term", requires_details: false }] })),
      http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json([{ id: 5, full_name: "Ravi RM", department: "RM" }])),
      http.post("*/api/v1/crm/transactions/", () => { transactionPosts += 1; return HttpResponse.json({}, { status: 201 }); }),
      http.post("*/api/v1/sourcing/prospects/", async ({ request }) => {
        leads.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 77, lead_no: "LD-000077" }, { status: 201 });
      }),
    );
    renderApp("/clients/1");
    await userEvent.click(await screen.findByRole("button", { name: "Submit business" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Create new lead" }));
    expect(dialog.getByLabelText(/Client name/)).toHaveValue("Asha Verma");
    expect(dialog.getByLabelText(/Client name/)).toBeDisabled();
    expect(dialog.getByLabelText(/Mobile/)).toHaveValue("98765 43210");
    await userEvent.click(dialog.getByRole("combobox", { name: /Product/ }));
    await userEvent.click(await screen.findByRole("option", { name: "SIP" }));
    // DETAIL.assigned_rm is 5: the client's responsible RM is pre-selected, the RM does not pick themself again
    await waitFor(() => expect(dialog.getByRole("combobox", { name: /Relationship Manager/ })).toHaveTextContent("Ravi RM"));
    await userEvent.click(dialog.getByRole("button", { name: "Create lead" }));
    await waitFor(() => expect(leads).toHaveLength(1));

    expect(leads[0]).toMatchObject({
      product: "SIP",
      existing_client: 1,
      assigned_rm: 5,
    });

    expect(leads[0]).not.toHaveProperty("organization_name");

    expect(transactionPosts).toBe(0);
    expect(await screen.findByRole("tab", { name: "Calls, follow-ups and documents" })).toBeInTheDocument();
  });
});

describe("Record KYC defaults the completion date to the IST date", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it.each([
    ["just after IST midnight (the UTC date is still 11 Nov)", "2026-11-11T19:00:00Z"],
    ["during an ordinary IST day", "2026-11-12T06:00:00Z"],
  ])("%s", async (_, now) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(now));
    server.use(RM());
    serveClient(() => ({
      ...DETAIL, kyc_status: "PENDING", kyc_completed_on: null,
      allowed_actions: ["edit", "create_review", "record_kyc"]
    }));
    const bodies: unknown[] = [];
    server.use(http.post("*/api/v1/clients/1/kyc/", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json(DETAIL);
    }));
    renderApp("/clients/1");
    await userEvent.click(await screen.findByRole("button", { name: "Record KYC" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Record KYC" }));
    expect(dialog.getByLabelText("Completed on")).toHaveValue("2026-11-12");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(bodies).toEqual([expect.objectContaining({ status: "COMPLETED", completed_on: "2026-11-12" })]));
  });
});
