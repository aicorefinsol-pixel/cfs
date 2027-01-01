/** Unread lead badge: where it shows, what marks a lead read, row markers and the business list pager. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeadRow } from "../leadHub/leadHubApi";
import { POLL_MS, UNREAD_KEY } from "./leadInbox";

const row = (id: number): LeadRow => ({
  id, lead_no: `LD-${id}`, name: `Client ${id}`, product: "LOAN", workflow: "STANDARD", stage: "ASSIGNED", stage_label: "Assigned",
  status: "ASSIGNED", source_employee: { id: 7, full_name: "Ravi Source" }, assigned_rm: null, processing_employee: null,
  parent_lead_no: null, expected_value: null, current_clock: null, overdue: false, created_at: "2026-12-08T04:00:00Z",
  actual_amount: null, converted: false, payment_status: null, existing_client_id: null, origin: "LEADS",
});
const summary = (dm: number[], business: number[]) =>
  http.get("*/api/v1/lead-inbox/summary/", () =>
    HttpResponse.json({ total: dm.length + business.length, dm: dm.length, business: business.length, dm_ids: dm, business_ids: business }),
  );

function serveList(seen: URL[], count: number, rows: LeadRow[]) {
  server.use(
    http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json([])),
    http.get("*/api/v1/lead-management/", ({ request }) => {
      seen.push(new URL(request.url));
      return HttpResponse.json({ count, results: rows });
    }),
  );
}
function countReads(reads: string[]) {
  server.use(http.post("*/api/v1/lead-inbox/:kind/:id/read/", ({ params }) => {
    reads.push(`${params.kind}/${params.id}`);
    return new HttpResponse(null, { status: 204 });
  }));
}
const mainNav = () => screen.findByRole("navigation", { name: "Main" });

describe("unread lead badge", () => {
  it("shows the count on the employee's Leads entry and marks unread rows, without marking anything read", async () => {
    const reads: string[] = [];
    serveList([], 2, [row(1), row(2)]);
    server.use(signedInAs("Loan"), summary([], [2]));
    countReads(reads);
    renderApp("/business-leads");
    const nav = await mainNav();
    const link = within(nav).getByRole("link", { name: /Leads/ });
    expect(await within(link).findByRole("status", { name: "1 unread lead" })).toHaveTextContent("1");
    const table = await screen.findByRole("table", { name: "Leads" });
    const second = (await within(table).findByText(/LD-2/)).closest("tr") as HTMLElement;
    expect(within(second).getByRole("img", { name: "Unread lead" })).toBeInTheDocument();
    expect(within(table).getAllByRole("img", { name: "Unread lead" })).toHaveLength(1);
    expect(reads).toEqual([]);
  });

  it("shows the total on the RM entry and each workflow's count on the workspace tabs", async () => {
    serveList([], 0, []);
    server.use(
      signedInAs("Relationship Manager"),
      summary([11, 12], [3]),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/my-leads/follow-ups/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json({ counts: { overdue: 0, today: 0, upcoming: 0 }, overdue: [], today: [], upcoming: [] })),
    );
    renderApp("/rm-workspace");
    const nav = await mainNav();
    expect(await within(within(nav).getByRole("link", { name: /Leads/ })).findByRole("status", { name: "3 unread leads" })).toBeInTheDocument();
    expect(within(screen.getByRole("tab", { name: /DM Assigned Leads/ })).getByRole("status", { name: "2 unread leads" })).toBeInTheDocument();
    expect(within(screen.getByRole("tab", { name: /^Leads/ })).getByRole("status", { name: "1 unread lead" })).toBeInTheDocument();
  });

  it("shows the Admin the count on the Sales menu and the CFS Pipeline tab", async () => {
    serveList([], 0, []);
    server.use(signedInAs("Admin"), summary([], [4, 5]));
    renderApp("/business-leads");
    const nav = await mainNav();
    expect(await within(within(nav).getByRole("link", { name: /Sales/ })).findByRole("status", { name: "2 unread leads" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Sales tabs" });
    expect(within(within(tabs).getByRole("link", { name: /CFS Pipeline/ })).getByRole("status")).toHaveTextContent("2");
    expect(within(screen.getByRole("tab", { name: /All pipeline/ })).getByRole("status")).toHaveTextContent("2");
  });

  it("shows no badge at zero", async () => {
    serveList([], 0, []);
    server.use(signedInAs("Loan"));
    const view = renderApp("/business-leads");
    await mainNav();
    await waitFor(() => expect(view.queryClient.getQueryState(UNREAD_KEY)?.status).toBe("success"));
    expect(screen.queryByRole("status", { name: /unread/ })).not.toBeInTheDocument();
  });

  it("pages the business list so older leads can be opened, and returns to page 1 when a filter changes", async () => {
    const seen: URL[] = [];
    serveList(seen, 60, [row(1)]);
    server.use(signedInAs("Loan"));
    renderApp("/business-leads");
    await userEvent.click(await screen.findByRole("button", { name: "Go to next page" }));
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("page")).toBe("2"));
    await userEvent.click(screen.getByRole("tab", { name: "Sent by me" }));
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("view")).toBe("sent"));
    expect(seen.at(-1)?.searchParams.get("page")).toBeNull();
  });

  it("keeps the chosen view in the workspace URL when the page resets", async () => {
    const seen: URL[] = [];
    serveList(seen, 60, [row(1)]);
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/rm-workspace/follow-ups/", () => HttpResponse.json({ counts: { overdue: 0, today: 0, upcoming: 0 }, overdue: [], today: [], upcoming: [] })),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
    );
    renderApp("/rm-workspace?tab=business");
    await userEvent.click(await screen.findByRole("button", { name: "Go to next page" }));
    await userEvent.click(screen.getByRole("tab", { name: "Sent by me" }));
    await userEvent.click(screen.getByRole("tab", { name: "DM Assigned Leads" }));
    await userEvent.click(await screen.findByRole("tab", { name: "Leads" }));
    expect(await screen.findByRole("tab", { name: "Sent by me", selected: true })).toBeInTheDocument();
  });

  it("marks only the opened marketing lead read, after it has loaded", async () => {
    const reads: string[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/11/", () => HttpResponse.json({
        id: 11, ref: "L-11", name: "Asha", phone: "9", email: "", city: "", product_interest: "", stage: "ASSIGNED", version: 1,
        assigned_at: null, call_history: [], next_followup_at: null,
      })),
    );
    countReads(reads);
    renderApp("/my-leads/11");
    await waitFor(() => expect(reads).toEqual(["dm/11"]));
  });

  it("does not mark a lead read when its page fails to load", async () => {
    const reads: string[] = [];
    server.use(
      signedInAs("Loan"),
      http.get("*/api/v1/lead-management/9/workspace/", () => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 })),
      http.get("*/api/v1/sourcing/prospects/9/workspace/", () => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 })),
    );
    countReads(reads);
    renderApp("/business-leads/9");
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
    expect(reads).toEqual([]);
  });

  it("polls every 60 seconds so the badge updates without a WebSocket", () => {
    expect(POLL_MS).toBe(60_000);
  });
});
