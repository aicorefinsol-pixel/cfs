/** Requirement 1 (insurance company visible in policy views) and Requirement 2 (renewal outcome:
 * decline with mandatory reason, reopen, renewal hidden while declined), 3 Nov 2026. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import { insurancePolicyApi } from "./clientPolicyApi";
import { CLIENT, baseHandlers, capture, err, page, policyWith, type Captured } from "./clientPolicy.fixtures";

const TATA = { id: 4, name: "Tata AIG", portal_name: "", portal_url: "", is_active: true };

function detailHandlers(policy = policyWith()) {
  return [
    ...baseHandlers(),
    http.get("*/api/v1/insurance/policies/40/", () => HttpResponse.json(policy)),
    http.get("*/api/v1/insurance/policies/40/history/", () => HttpResponse.json([])),
  ];
}

describe("Insurance company in policy views", () => {
  it("shows each policy's own insurance company in the list, and searches by it", async () => {
    const seen: Captured[] = [];
    const star = policyWith();
    const tata = policyWith({ id: 41, company: TATA }, { id: 201, policy_number: "TATA/1" });
    server.use(...baseHandlers(), http.get("*/api/v1/insurance/policies/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(page([star, tata]));
    }));
    renderApp("/insurance/policies");
    const table = await screen.findByRole("table", { name: "Insurance policies" });
    expect(within(table).getByRole("columnheader", { name: "Insurance company" })).toBeInTheDocument();
    await within(table).findByText("TATA/1");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("SH/2026/0001");
    expect(rows[0]).toHaveTextContent("Star Health");
    expect(rows[1]).toHaveTextContent("TATA/1");
    expect(rows[1]).toHaveTextContent("Tata AIG");
    expect(rows[1]).not.toHaveTextContent("Star Health");
    await userEvent.type(screen.getByLabelText("Search client, policy number or company"), "tata");
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("q")).toBe("tata"));
  });

  it("shows the insurance company on the policy details page", async () => {
    server.use(...detailHandlers(policyWith({ company: { ...TATA, portal_url: "https://tata.example.com", portal_name: "Tata portal" } })));
    renderApp("/insurance/policies/40");
    expect(await screen.findByRole("heading", { name: "Policy SH/2026/0001" })).toBeInTheDocument();
    expect(screen.getByText("Tata AIG · Health · Kavita Sharma")).toBeInTheDocument();
    const facts = screen.getByText("Insurance company").nextElementSibling;
    expect(facts).toHaveTextContent("Tata AIG");
  });

  it("filters the policy list by renewal outcome", async () => {
    const seen: Captured[] = [];
    server.use(...baseHandlers(), http.get("*/api/v1/insurance/policies/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(page([policyWith({ renewal_status: "DECLINED" })]));
    }));
    renderApp("/insurance/policies?renewal=declined");
    const table = await screen.findByRole("table", { name: "Insurance policies" });
    expect(await within(table).findByText("Renewal declined")).toBeInTheDocument();
    expect(seen[0].url.searchParams.get("renewal")).toBe("declined");
  });
});

describe("Renewal outcome on the policy page", () => {
  it("records a decline only with a reason, and never calls renew", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    const declined = policyWith({ version: 4, renewal_status: "DECLINED",
      renewal_declined: { reason: "Premium too high", declined_at: "2026-11-10T06:30:00Z", declined_by_name: "Asha Verma" } });
    server.use(...detailHandlers(),
      http.post("*/api/v1/insurance/policies/40/renew/", async (info) => { await record(info); return HttpResponse.json(policyWith()); }),
      http.post("*/api/v1/insurance/policies/40/decline-renewal/", async (info) => { await record(info); return HttpResponse.json(declined); }));
    renderApp("/insurance/policies/40");
    expect((await screen.findAllByText("Renewal pending")).length).toBe(2); // header chip and details row
    await userEvent.click(screen.getByRole("button", { name: "Client declined renewal" }));
    const dialog = await screen.findByRole("dialog", { name: "Client declined renewal" });
    expect(dialog).toHaveTextContent("No new term is created");
    await userEvent.type(within(dialog).getByLabelText(/Reason the client declined/), "   ");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record decline" }));
    expect(await within(dialog).findByText("Enter the reason.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    await userEvent.type(within(dialog).getByLabelText(/Reason the client declined/), "Premium too high");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record decline" }));
    expect(await screen.findByText("Renewal recorded as declined.")).toBeInTheDocument();
    expect(seen).toHaveLength(1);
    expect(seen[0].url.pathname).toBe("/api/v1/insurance/policies/40/decline-renewal/");
    expect(seen[0].body).toEqual({ version: 3, reason: "Premium too high" });
    const alert = screen.getByText(/Renewal declined by the client: Premium too high/);
    expect(alert).toHaveTextContent("recorded by Asha Verma");
    expect(screen.queryByRole("button", { name: "Renew" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Client declined renewal" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reopen renewal" })).toBeInTheDocument();
    expect(screen.getAllByText("Active").length).toBeGreaterThan(0); // lifecycle status unchanged
  });

  it("reopens a declined renewal with a reason", async () => {
    const seen: Captured[] = [];
    const declined = policyWith({ version: 4, renewal_status: "DECLINED",
      renewal_declined: { reason: "Premium too high", declined_at: "2026-11-10T06:30:00Z", declined_by_name: "Asha Verma" } });
    server.use(...detailHandlers(declined), http.post("*/api/v1/insurance/policies/40/reopen-renewal/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(policyWith({ version: 5 }));
    }));
    renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Reopen renewal" }));
    const dialog = await screen.findByRole("dialog", { name: "Reopen this renewal" });
    await userEvent.type(within(dialog).getByLabelText(/Reason for reopening/), "Client agreed after a call");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reopen renewal" }));
    expect(await screen.findByText("Renewal reopened: it is pending again.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 4, reason: "Client agreed after a call" });
    expect(screen.getByRole("button", { name: "Renew" })).toBeInTheDocument();
  });

  it("shows the server's refusal and keeps the dialog open", async () => {
    server.use(...detailHandlers(), http.post("*/api/v1/insurance/policies/40/decline-renewal/", () =>
      err(400, "validation_error", "Check the highlighted fields.", { reason: ["At most 1000 characters."] })));
    renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Client declined renewal" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason the client declined/), "x");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record decline" }));
    expect(await within(dialog).findByText("At most 1000 characters.")).toBeInTheDocument();
  });

  it("offers no decision on a cancelled policy", async () => {
    server.use(...detailHandlers(policyWith({ status: "CANCELLED", status_label: "Cancelled", renewal_status: "NOT_APPLICABLE" })));
    renderApp("/insurance/policies/40");
    expect(await screen.findByText(/This policy is cancelled/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Client declined renewal" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reopen renewal" })).toBeNull();
  });

  it("shows the renewal outcome next to each policy on the client page", async () => {
    server.use(...baseHandlers(),
      http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(CLIENT)),
      http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json([])),
      http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([policyWith({ renewal_status: "DECLINED" })]))));
    renderApp("/insurance/clients/9");
    const table = await screen.findByRole("table", { name: "Policies of Kavita Sharma" });
    await within(table).findByText("SH/2026/0001");
    const row = within(table).getAllByRole("row")[1];
    expect(row).toHaveTextContent("Star Health");
    expect(row).toHaveTextContent("Renewal declined");
  });

  it("calls the decline and reopen endpoints with version and reason", async () => {
    const seen: Captured[] = [];
    server.use(http.post(/\/api\/v1\/insurance\/policies\/40\/(decline|reopen)-renewal\/$/, async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(policyWith());
    }));
    await insurancePolicyApi.renewalDecision(40, "decline", 3, "No longer needed");
    await insurancePolicyApi.renewalDecision(40, "reopen", 4, "Changed mind");
    expect(seen.map((s) => [s.url.pathname, s.body])).toEqual([
      ["/api/v1/insurance/policies/40/decline-renewal/", { version: 3, reason: "No longer needed" }],
      ["/api/v1/insurance/policies/40/reopen-renewal/", { version: 4, reason: "Changed mind" }],
    ]);
  });
});
