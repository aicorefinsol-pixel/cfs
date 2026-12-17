/** Live KRA preview on My dashboard (29 Oct 2026): actual, target, achievement, score and points
 * as the backend engine returns them; placeholders and an unresolved plan are never scored; the
 * preview is always labelled as not official. */
import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KraPreview, KraPreviewLine, RmSummary } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { formatValue } from "./rmDaily";

const line = (code: string, over: Partial<KraPreviewLine> = {}): KraPreviewLine => ({
  kpi: code, metric_code: code, label: code, weight: "1.00", unit: "COUNT", metric_unit: "COUNT", direction: "HIGHER",
  basis: "PER_MONTH", target: { state: "APPROVED", source: "PLAN", placeholder: false, value: "5.0000", effective: "5.0", eligible_working_days: null },
  actual: "2.0", na_reason: "", pending_cases: null, achievement_pct: "40.0", score_pct: "10.00", points: "0.100000",
  status: "SCORED", status_reason: "", ...over,
});

const preview = (over: Partial<KraPreview> = {}): KraPreview => ({
  official: false, note: "Live preview, measured now with the KRA engine.", cutoff: "2026-12-20T12:00:00+05:30", provisional: true,
  plan: { state: "RESOLVED", source: "DEFAULT", reason: "", configuration: "RM_KRA", version: 1, version_status: "ACTIVE", effective_from: "2026-12-01", reference: null },
  lines: [
    line("RM_R01", { unit: "INR", metric_unit: "INR", target: { state: "APPROVED", source: "PLAN", placeholder: false, value: "200000.0000", effective: "200000.0", eligible_working_days: null },
      actual: "50000.0", achievement_pct: "25.0", score_pct: "10.00", points: "0.100000" }),
    line("RM_R08", { weight: "0.60", basis: "PER_WORKING_DAY", target: { state: "OVERRIDE", source: "OVERRIDE", placeholder: false, value: "15.0000", effective: "375.0", eligible_working_days: 25 },
      actual: "300.0", achievement_pct: "80.0", score_pct: "60.00", points: "0.360000" }),
    line("RM_R11", { weight: "0.50", basis: "PER_WORKING_DAY", target: { state: "PLACEHOLDER", source: "PLAN", placeholder: true, value: null, effective: null, eligible_working_days: 25 },
      actual: "12.0", achievement_pct: null, score_pct: null, points: null, status: "TARGET_AWAITING_APPROVAL", status_reason: "Target awaiting approval: score pending." }),
    line("RM_R06", { unit: "PERCENT", metric_unit: "PERCENT", direction: "LOWER", actual: null, na_reason: "NO_OPEN_OPPORTUNITIES",
      achievement_pct: null, score_pct: null, points: null, status: "NOT_APPLICABLE" }),
  ],
  total: { state: "SCORE_PENDING", reason: "Score pending: target awaiting approval or missing for RM_R11.", points_before_deductions: null,
    applicable_max: null, scaled_before_deductions: null, band: null },
  ...over,
});

const month = (kra: KraPreview | null): RmSummary => ({
  employee: 5, employee_name: "Ravi RM", year: 2026, month: 12, period_state: "CURRENT", metrics: [],
  transactions: { SUBMITTED: 0, VERIFIED: 1, REJECTED: 0, REVERSED: 0 }, open_opportunities: 0, note: "Preview.", kra,
});

function serve(body: RmSummary) {
  server.use(
    signedInAs("Relationship Manager"),
    http.get("*/api/v1/crm/dashboard/me/", () => HttpResponse.json(body)),
  );
}

describe("My dashboard: live KRA preview", () => {
  it("shows actual, effective target, achievement, score and points, labelled as a preview", async () => {
    serve(month(preview()));
    renderApp("/crm/my-dashboard");
    const section = await screen.findByRole("region", { name: "Ravi RM KRA live preview" });
    expect(within(section).getByText(/Live preview — not the official KRA score/)).toBeInTheDocument();
    const table = within(section).getByRole("table", { name: "Ravi RM actual versus target" });
    const sip = within(table).getByText("SIP booked").closest("tr") as HTMLElement;
    expect(sip).toHaveTextContent(formatValue("50000.0", "INR"));
    expect(sip).toHaveTextContent(formatValue("200000.0", "INR"));
    expect(sip).toHaveTextContent("per month");
    expect(sip).toHaveTextContent("25%");
    expect(sip).toHaveTextContent("0.10 / 1.00");
    const calls = within(table).getByText("Outbound calls").closest("tr") as HTMLElement;
    expect(calls).toHaveTextContent("375");
    expect(calls).toHaveTextContent("per working day × 25 working days");
    expect(calls).toHaveTextContent("your own target");
    expect(calls).toHaveTextContent("0.36 / 0.60");
  });

  it("never shows a placeholder's value or score and withholds the total", async () => {
    serve(month(preview()));
    renderApp("/crm/my-dashboard");
    const section = await screen.findByRole("region", { name: "Ravi RM KRA live preview" });
    const meetings = within(section).getByText("Qualifying meetings").closest("tr") as HTMLElement;
    expect(meetings).toHaveTextContent("Target awaiting approval");
    expect(meetings).toHaveTextContent("score pending");
    expect(within(meetings).queryByText(/\/ 0\.50/)).not.toBeInTheDocument();
    const stale = within(section).getByText("Stale pipeline").closest("tr") as HTMLElement;
    expect(stale).toHaveTextContent("lower is better");
    expect(stale).toHaveTextContent("Not applicable");
    expect(within(section).getByLabelText("Ravi RM preview total")).toHaveTextContent("Score pending.");
  });

  it("explains an unresolved plan and scores nothing", async () => {
    serve(month(preview({
      plan: { state: "NO_PLAN", source: null, reason: "No plan default for this department and the employee's system role(s).",
        configuration: null, version: null, version_status: null, effective_from: null,
        reference: { configuration: "RM_KRA", version: 1, status: "DRAFT", effective_from: "2026-12-01" } },
      lines: [line("RM_R01", { status: "PLAN_NOT_RESOLVED", achievement_pct: null, score_pct: null, points: null,
        target: { state: "REFERENCE_ONLY", source: "PLAN", placeholder: false, value: "200000.0000", effective: "200000.0", eligible_working_days: null }, unit: "INR" })],
      total: { state: "NOT_AVAILABLE", reason: "No KRA plan applies to you for this month.", points_before_deductions: null,
        applicable_max: null, scaled_before_deductions: null, band: null },
    })));
    renderApp("/crm/my-dashboard");
    const section = await screen.findByRole("region", { name: "Ravi RM KRA live preview" });
    expect(within(section).getByText(/No KRA plan applies to you for this month: No plan default/)).toBeInTheDocument();
    expect(within(section).getByText(/RM_KRA v1 \(DRAFT, from 2026-12-01\); nothing is scored/)).toBeInTheDocument();
    const sip = within(section).getByText("SIP booked").closest("tr") as HTMLElement;
    expect(sip).toHaveTextContent("plan not in force");
    expect(sip).toHaveTextContent("Plan not in force · score pending");
    expect(within(section).getByLabelText("Ravi RM preview total")).toHaveTextContent("No preview score.");
  });

  it("keeps the plain actuals table when the backend sends no preview", async () => {
    serve({ ...month(null), metrics: [{ code: "RM_R01", label: "R01 SIP", unit: "INR", actual: "1.0", na_reason: "", detail: {} }] });
    renderApp("/crm/my-dashboard");
    expect(await screen.findByRole("table", { name: "Ravi RM measured actuals" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Ravi RM KRA live preview" })).not.toBeInTheDocument();
  });
});

describe("My dashboard: R13 link to the review schedule", () => {
  it("links the portfolio-review row to the RM's review schedule", async () => {
    serve(month(preview({ lines: [line("RM_R13", { unit: "PERCENT", metric_unit: "PERCENT", actual: "50.0", achievement_pct: "50.0", score_pct: "40.00", points: "0.240000", weight: "0.60" })] })));
    renderApp("/crm/my-dashboard");
    const section = await screen.findByRole("region", { name: "Ravi RM KRA live preview" });
    const link = within(section).getByRole("link", { name: "See which clients are due for a review" });
    expect(link).toHaveAttribute("href", "/clients/review-schedule");
  });
});
