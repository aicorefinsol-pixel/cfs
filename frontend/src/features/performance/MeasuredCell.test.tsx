/** Official KRA month (29 Oct 2026): the stored actual vs target of each measured KPI on the
 * employee's Home and in the HR / Admin month review, labelled as the official stored result. */
import { render, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KraMyHistory, KraMyMonth } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { formatValue } from "../crm/rmDaily";
import { MeasuredCell } from "./MeasuredCell";

const HISTORY: KraMyHistory = {
  employee: { id: 5, full_name: "Ravi RM", date_of_joining: "2025-01-10" },
  current: { year: 2026, month: 12 },
  months: [{ id: 7, year: 2026, month: 12, state: "FINALIZED", final_total: "3.320000", max_points_applicable: "10.000000", scaled_total: "3.320000", band: "Performance Concern" }],
};
const MONTH: KraMyMonth = {
  id: 7, year: 2026, month: 12, state: "FINALIZED", auto_total: "3.320000", final_total: "3.320000",
  max_points_applicable: "10.000000", scaled_total: "3.320000", band: "Performance Concern", acknowledged_at: null, deductions: [],
  kpis: [
    { name: "R01 SIP booked (new monthly SIP value)", weight: "1.00", not_applicable: false, na_label: null, achievement_pct: "25.000000",
      benchmark_pct: "10.000000", auto_points: "0.100000", final_points: "0.100000", components: [],
      actual_value: "50000.0000", target_value: "200000.0000", unit: "INR", direction: "HIGHER", target_basis: "PER_MONTH", target_source: "PLAN", eligible_working_days: null },
    { name: "R08 Outbound calls made (per working day)", weight: "0.60", not_applicable: false, na_label: null, achievement_pct: "80.000000",
      benchmark_pct: "60.000000", auto_points: "0.360000", final_points: "0.360000", components: [],
      actual_value: "400.0000", target_value: "500.0000", unit: "COUNT", direction: "HIGHER", target_basis: "PER_WORKING_DAY", target_source: "OVERRIDE", eligible_working_days: 25 },
    { name: "Execution discipline", weight: "1.00", not_applicable: false, na_label: null, achievement_pct: "90.000000", auto_points: "0.800000",
      final_points: "0.800000", components: [], actual_value: null, target_value: null, unit: "", direction: "", target_basis: "", target_source: "", eligible_working_days: null },
  ],
};

describe("Official KRA month: actual vs target", () => {
  it("shows the stored actual against the stored effective target on the employee's Home", async () => {
    server.use(
      signedInAs("Employee"),
      http.get("*/api/v1/performance/my/kra-months/", () => HttpResponse.json(HISTORY)),
      http.get("*/api/v1/performance/my/kra-months/:id/", () => HttpResponse.json(MONTH)),
      http.get("*/api/v1/performance/my/annual/", () => HttpResponse.json({ year: 2026, applicable_months: 0, annual_total: null, annual_average: null, maximum_total: "0", months: [], excluded: [] })),
      http.get("*/api/v1/performance/reports/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
    );
    renderApp("/");
    const table = await screen.findByRole("table", { name: "KPI scores December 2026" });
    expect(screen.getByText(/Official stored result of the monthly KRA calculation/)).toBeInTheDocument();
    const sip = within(table).getByText("R01 SIP booked (new monthly SIP value)").closest("tr") as HTMLElement;
    expect(sip).toHaveTextContent(`${formatValue("50000.0000", "INR")} of ${formatValue("200000.0000", "INR")}`);
    expect(sip).toHaveTextContent("per month");
    const calls = within(table).getByText("R08 Outbound calls made (per working day)").closest("tr") as HTMLElement;
    expect(calls).toHaveTextContent("400 of 500");
    expect(calls).toHaveTextContent("per working day × 25 working days");
    expect(calls).toHaveTextContent("employee's own target");
    const task = within(table).getByText("Execution discipline").closest("tr") as HTMLElement;
    expect(task).toHaveTextContent("—");
  });

  it("marks a lower-is-better KPI and shows a dash when nothing was measured", () => {
    const { container } = render(<MeasuredCell row={{ actual_value: "50.0000", target_value: "10.0000", unit: "PERCENT", direction: "LOWER", target_basis: "PER_MONTH", target_source: "PLAN" }} />);
    expect(container).toHaveTextContent("50% of 10%");
    expect(container).toHaveTextContent("lower is better");
    const empty = render(<MeasuredCell row={{ actual_value: null, target_value: null }} />);
    expect(empty.container).toHaveTextContent("—");
  });
});
