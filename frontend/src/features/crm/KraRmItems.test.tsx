/** 23 Oct 2026 coordinated KRA / RM implementation, frontend parts of item A (an activity can be
 * linked to one of the client's open opportunities) and item K (a month that has not started is a
 * friendly state, not an error; the default month is the current IST month). */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { OpportunityRow, RmSummary } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import { LogActivityDialog } from "./CrmDialogs";
import { istMonth } from "./RmDashboardPages";

const OPTIONS = {
  activity_kinds: [{ code: "PHONE_CALL", name: "Phone call", is_meeting: false }],
  meeting_modes: [], product_categories: [],
};
const OPP: OpportunityRow = {
  id: 11, rm: 3, rm_name: "Ravi RM", client: 5, client_code: "C-5", lead: null, lead_ref: null, product_category: "SIP",
  product_category_name: "SIP", potential_value: "5000", expected_close: null, stage: "OPEN", notes: "",
  opened_at: "2026-11-02T10:00:00+05:30", last_activity_at: null, closed_at: null, close_reason: "", version: 1,
};
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });

describe("Log activity: opportunity link (item A)", () => {
  function serve() {
    const sent: Record<string, unknown>[] = [];
    const queries: URL[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/opportunities/", ({ request }) => { queries.push(new URL(request.url)); return HttpResponse.json(page([OPP])); }),
      http.post("*/api/v1/crm/activities/", async ({ request }) => {
        sent.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 1 }, { status: 201 });
      }),
    );
    return { sent, queries };
  }

  it("lists only this client's open opportunities and sends the chosen one", async () => {
    const { sent, queries } = serve();
    renderWithProviders(<LogActivityDialog clientId={5} onClose={() => undefined} />);
    await userEvent.click(await screen.findByRole("combobox", { name: /Opportunity/ }));
    await userEvent.click(await screen.findByRole("option", { name: /SIP · ₹5000/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ client: 5, kind: "PHONE_CALL", opportunity: 11 });
    expect(queries[0].searchParams.get("client")).toBe("5");
    expect(queries[0].searchParams.get("stage")).toBe("OPEN");
  });

  it("logs a client-level activity with no opportunity by default", async () => {
    const { sent } = serve();
    renderWithProviders(<LogActivityDialog clientId={5} onClose={() => undefined} />);
    await screen.findByRole("combobox", { name: /Opportunity/ });
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].opportunity).toBeNull();
  });

  it("shows the server's opportunity error next to the field", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/opportunities/", () => HttpResponse.json(page([OPP]))),
      http.post("*/api/v1/crm/activities/", () => HttpResponse.json(
        { code: "validation_error", message: "Please correct the highlighted fields.", fields: { opportunity: ["Choose one of this client's opportunities."] } }, { status: 400 })),
    );
    renderWithProviders(<LogActivityDialog clientId={5} onClose={() => undefined} />);
    await userEvent.click(await screen.findByRole("combobox", { name: /Opportunity/ }));
    await userEvent.click(await screen.findByRole("option", { name: /SIP/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Choose one of this client's opportunities.")).toBeInTheDocument();
  });
});

const summary = (over: Partial<RmSummary>): RmSummary => ({
  employee: 3, employee_name: "Ravi RM", year: 2026, month: 11, period_state: "CURRENT",
  metrics: [{ code: "RM_R08", label: "R08 Outbound calls", unit: "COUNT", actual: "12", na_reason: "", detail: {} }],
  transactions: { SUBMITTED: 0, VERIFIED: 1, REJECTED: 0, REVERSED: 0 } as RmSummary["transactions"],
  open_opportunities: 2, note: "Preview", ...over,
});

describe("RM dashboard months (item K)", () => {
  it("defaults to the current IST month", () => {
    // 31 Oct 2026 20:00 UTC is already 1 Nov in IST.
    expect(istMonth(new Date("2026-10-31T20:00:00Z"))).toBe("2026-11");
    expect(istMonth(new Date("2026-10-31T18:00:00Z"))).toBe("2026-10");
  });

  it("shows a friendly message for a month that has not started", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json(summary({ period_state: "FUTURE", metrics: [], note: "This month has not started yet, so there is nothing to measure." }))),
    );
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText(/has not started yet/, { selector: ".MuiAlert-message" })).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert", { name: /error/i })).not.toBeInTheDocument();
  });

  it("shows the measured actuals of a month in progress as provisional", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json(summary({}))),
    );
    renderApp("/crm/my-dashboard");
    expect(await screen.findByText(/month in progress \(provisional\)/)).toBeInTheDocument();
    expect(screen.getByText("R08 Outbound calls")).toBeInTheDocument();
  });
});
