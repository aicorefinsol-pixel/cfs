/** P5 (27 Oct 2026): an Operations member reads a client for KYC only - the profile never asks
 * for portfolio values or reviews (the server refuses them too). */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClientDetail } from "../../api/types";
import { makeMe, server } from "../../test/server";
import { renderApp } from "../../test/utils";

const DETAIL: ClientDetail = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "XXXXXX3210", email: "a***@example.com", city: "Jaipur",
  client_type: null, potential: null, kyc_status: "PENDING", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
  onboarded_at: "2026-10-18T10:00:00Z", version: 4, pan: "XXXXXX234F", kyc_completed_on: null, remarks: "", mobile_override: false,
  source_lead: null, allowed_actions: ["record_kyc"], review_due_on: null };

describe("Client data for KYC verifiers (P5)", () => {
  it("shows no portfolio or reviews and never requests them", async () => {
    const asked: string[] = [];
    server.events.on("request:start", ({ request }) => { // the menu's feature-access question (portfolio-reviews/access/) carries no client data
      if (/portfolio|reviews|holdings/.test(request.url) && !/portfolio-reviews\/access\//.test(request.url)) asked.push(request.url); });
    server.use(
      http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", { department_capabilities: ["department.verify_kyc"] }))),
      http.get("*/api/v1/clients/1/", () => HttpResponse.json(DETAIL)),
    );
    renderApp("/clients/1");
    expect(await screen.findByRole("heading", { name: "CFS-00001 · Asha Verma" })).toBeInTheDocument();
    expect(screen.queryByText(/Review due/)).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Portfolio & reviews" }));
    expect(screen.getByText("Portfolio values and reviews are not shown to KYC verifiers.")).toBeInTheDocument();
    await waitFor(() => expect(asked).toEqual([]));
    server.events.removeAllListeners();
  });
});
