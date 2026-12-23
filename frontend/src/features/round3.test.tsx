/** Round 3 (WS-A) screen fixes: the Convert button follows the permission the convert API
 * checks (leads.work_own_leads), and the deduction dialog states the month's own deduction cap
 * (the plan setting) instead of a fixed 50%. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KraReviewMonth, MyLead } from "../api/types";
import { makeMe, server, signedInAs } from "../test/server";
import { renderApp } from "../test/utils";

const MINE: MyLead = { insurance_type: null, insurance_type_details: "", id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur",
  product_interest: "", stage: "ASSIGNED", assigned_at: "2026-10-13T05:00:00Z", call_history: [], next_followup_at: null,
  closure_pending: null, last_closure_rejection: null };

describe("Interested follows the API permission (Round 3; Dec 2026: replaces the lead-page Convert button)", () => {
  it("is offered to a user who may work own leads, even without the client permission", async () => {
    const rm = makeMe("Relationship Manager");
    server.use(
      http.get("*/api/v1/auth/me/", () => HttpResponse.json(
        { ...rm, permissions: rm.permissions.filter((p) => p !== "clients.work_own_clients") })),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)));
    renderApp("/my-leads/7");
    expect(await screen.findByRole("button", { name: "Interested" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Convert to client" })).not.toBeInTheDocument();
  });
});

const MONTH: KraReviewMonth = {
  id: 7, employee: 42, employee_name: "Rahul Verma", is_own_month: false, year: 2026, month: 11,
  status: "UNDER_REVIEW", version: 4, plan_version: 3, cutoff_at: "2026-12-01T00:00:00+05:30", provisional: false,
  max_points_applicable: "10.000000", auto_total: "6.800000", adjustment_total: "0.000000", deduction_total: "0.000000",
  final_total: "6.800000", scaled_total: "6.800000", band: "Needs Improvement", band_ceiling: "",
  deduction_cap: { limit_pct: "40.00", base_points: "6.800000", limit_points: "2.720000", eligible_points: "0.000000", applied: false },
  deduction_rules: [
    { id: 12, code: "DATA_INCONSISTENCY", name: "Data inconsistency", kind: "PERCENT_RANGE", scope: "OVERALL", min_pct: "10.00", max_pct: "40.00" },
  ],
  reopen_count: 0, reviewed_by: null, reviewed_at: null, finalized_by: null, finalized_at: null,
  kpis: [], deduction_applications: [], deduction_lines: [], blockers: [],
};

describe("Deduction dialog states the month's own cap (Round 3, G-12)", () => {
  it("shows the plan's cap, not a fixed 50%", async () => {
    server.use(signedInAs("HR"),
      http.get("*/api/v1/performance/months/:id/", () => HttpResponse.json(MONTH)));
    renderApp("/performance/months/7");
    await userEvent.click(await screen.findByRole("button", { name: "Apply deduction" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/never take more than 40\.00% of the month's points/)).toBeInTheDocument();
    expect(dialog.queryByText(/50%/)).toBeNull();
  });
});
