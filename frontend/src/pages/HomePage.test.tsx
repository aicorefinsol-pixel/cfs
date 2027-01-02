import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KraMyAnnual, KraMyHistory, KraMyMonth, LegacyPerformanceRow, RoleName } from "../api/types";
import { server, signedInAs } from "../test/server";
import { renderApp } from "../test/utils";

// Fixed data (no clocks): the backend decides the states and the current month.
const HISTORY: KraMyHistory = {
  employee: { id: 42, full_name: "Rahul Verma", date_of_joining: "2025-01-10" },
  current: { year: 2026, month: 11 },
  months: [
    { id: 3, year: 2026, month: 11, state: "PROVISIONAL", final_total: "3.000000", max_points_applicable: "3.000000", scaled_total: "10.000000", band: "Performance Concern" },
    { id: 2, year: 2026, month: 10, state: "PENDING_REVIEW", final_total: null, max_points_applicable: null, scaled_total: null, band: null },
    { id: 1, year: 2026, month: 9, state: "FINALIZED", final_total: "7.800000", max_points_applicable: "8.500000", scaled_total: "9.176471", band: "Consistent Performer" },
  ],
};
const KPI = (name: string, auto: string, final: string) => ({
  name, weight: "3.00", not_applicable: false, na_label: null, achievement_pct: "100.000000",
  auto_points: auto, final_points: final,
  components: [{ label: "Feed Upload", applicable: true, na_label: null, achievement_pct: "100.000000", on_time_count: 2, late_count: 0, overdue_count: 0 }],
});
const NA_KPI = {
  name: "Financial Accuracy", weight: "1.50", not_applicable: true, na_label: "Not applicable this month",
  achievement_pct: null, auto_points: "0.000000", final_points: "0.000000",
  components: [{ label: "HR FINANCIAL_ACCURACY", applicable: false, na_label: "Awaiting HR assessment", achievement_pct: null, on_time_count: 0, late_count: 0, overdue_count: 0 }],
};
const MONTHS: Record<number, KraMyMonth> = {
  3: { id: 3, year: 2026, month: 11, state: "PROVISIONAL", auto_total: "3.000000", final_total: "3.000000", max_points_applicable: "3.000000", scaled_total: "10.000000", band: "Performance Concern", kpis: [KPI("Accuracy", "3.000000", "3.000000"), NA_KPI], deductions: [] },
  2: { id: 2, year: 2026, month: 10, state: "PENDING_REVIEW" },
  1: { id: 1, year: 2026, month: 9, state: "FINALIZED", auto_total: "7.800000", final_total: "7.550000", max_points_applicable: "8.500000", scaled_total: "8.882353", band: "Consistent Performer", kpis: [KPI("Accuracy", "3.000000", "2.750000")], deductions: [{ rule: "Delayed system update", kpi: "Accuracy", component: "", points: "0.250000" }] },
};
const ANNUAL: KraMyAnnual = {
  year: 2026, applicable_months: 1, annual_total: "8.882353", annual_average: "8.882353", annual_band: "Consistent Performer", maximum_total: "120.00",
  months: [{ id: 1, month: 9, final_total: "7.550000", max_points_applicable: "8.500000", scaled_total: "8.882353", band: "Consistent Performer" }],
  excluded: [{ month: 10, reason: "NOT_FINALIZED" }],
};
const LEGACY: LegacyPerformanceRow[] = [
  { id: 9, employee: { id: 42, employee_id: "E42", full_name: "Rahul Verma" }, year: 2025, month: 8, status: "FINALIZED", overall_score: "82.50", performance_band: "Very Good" },
];

function serve(history: KraMyHistory = HISTORY) {
  const legacyRequests: URL[] = [];
  server.use(
    http.get("*/api/v1/performance/my/kra-months/", () => HttpResponse.json(history)),
    http.get("*/api/v1/performance/my/kra-months/:id/", ({ params }) => HttpResponse.json(MONTHS[Number(params.id)])),
    http.get("*/api/v1/performance/my/annual/", () => HttpResponse.json(ANNUAL)),
    http.get("*/api/v1/performance/reports/", ({ request }) => {
      legacyRequests.push(new URL(request.url));
      return HttpResponse.json({ count: LEGACY.length, next: null, previous: null, results: LEGACY });
    }),
  );
  return legacyRequests;
}

describe("Employee Home: my performance (Phase 7.4)", () => {
  it("explains that there is nothing to show without an employee record", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/");
    expect(await screen.findByText(/No employee record is linked to your login/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Welcome, Asha" })).toBeInTheDocument();
  });

  for (const role of ["Employee", "HR"] as RoleName[]) {
    it(`shows ${role} their own current month, annual figures, trend and finalized legacy history`, async () => {
      server.use(signedInAs(role));
      const legacyRequests = serve();
      renderApp("/");
      const current = await screen.findByLabelText("Current month");
      // The 10-point score (3.00 of 3.00 applicable points = 10.00 of 10) and the raw points.
      expect(within(current).getByText("10.00 / 10")).toBeInTheDocument();
      expect(within(current).getByText("3.00 of 3.00 applicable points")).toBeInTheDocument();
      expect(within(current).getByText("Performance Concern (provisional)")).toBeInTheDocument();
      const annual = await screen.findByLabelText("Annual 2026");
      expect(await within(annual).findAllByText("8.88")).toHaveLength(2); // total and average, 10-point scale
      expect(within(annual).getByText("Finalized months counted: 1")).toBeInTheDocument();
      expect(within(annual).getByText("Consistent Performer")).toBeInTheDocument(); // P-20 annual band
      const trend = screen.getByRole("list", { name: "Monthly trend 2026" });
      const labels = within(trend).getAllByRole("listitem").map((item) => item.getAttribute("aria-label"));
      expect(labels).toContain("November: 10.00 of 10, provisional");
      expect(labels).toContain("October: under review, score pending");
      expect(labels).toContain("September: 9.18 of 10, finalized"); // 7.80 of 8.50 applicable
      expect(labels).toContain("January: no result");
      expect(screen.getByTestId("bar-11")).toHaveAttribute("data-state", "PROVISIONAL");
      expect(screen.queryByTestId("bar-10")).toBeNull(); // pending: no bar
      expect(screen.queryByTestId("bar-1")).toBeNull(); // no result: never drawn as 0
      const legacy = await screen.findByRole("table", { name: "Earlier results" });
      expect(within(legacy).getByText("August 2025")).toBeInTheDocument();
      expect(within(legacy).getByText("82.50")).toBeInTheDocument();
      expect(legacyRequests).toHaveLength(1);
      const query = legacyRequests[0].searchParams;
      expect([query.get("employee"), query.get("status"), query.get("page_size")]).toEqual(["42", "FINALIZED", "200"]);
    });
  }

  it("shows the provisional month's KPIs with N/A labels", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/");
    const table = await screen.findByRole("table", { name: "KPI scores November 2026" });
    expect(within(table).getByText("Accuracy")).toBeInTheDocument();
    expect(within(table).getByText("Not applicable this month")).toBeInTheDocument();
    expect(within(table).getByText("Awaiting HR assessment")).toBeInTheDocument();
    expect(screen.getByText(/Provisional: the month is still running/)).toBeInTheDocument();
  });

  it("shows no score for a month under review", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/");
    const history = await screen.findByRole("table", { name: "My KRA months" });
    const row = within(history).getByText("October 2026").closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "View" }));
    const details = await screen.findByLabelText("Details October 2026");
    expect(within(details).getByText(/Under review – score pending/)).toBeInTheDocument();
    expect(within(details).queryByRole("table")).toBeNull();
  });

  it("shows a finalized month's deductions as rule, target and points only", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/");
    const history = await screen.findByRole("table", { name: "My KRA months" });
    const row = within(history).getByText("September 2026").closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "View" }));
    const deductions = await screen.findByRole("table", { name: "Deductions September 2026" });
    expect(within(deductions).getAllByRole("columnheader").map((c) => c.textContent)).toEqual(["Deduction", "Applies to", "Points"]);
    expect(within(deductions).getByText("Delayed system update")).toBeInTheDocument();
    expect(within(deductions).getByText("0.25")).toBeInTheDocument();
    expect(screen.queryByText(/evidence|reason/i)).toBeNull();
  });

  it("says when there are no KRA results yet", async () => {
    server.use(signedInAs("Employee"));
    serve({ ...HISTORY, months: [] });
    renderApp("/");
    expect(await screen.findByText("No KRA results yet.")).toBeInTheDocument();
    expect(screen.getByText("Not calculated yet.")).toBeInTheDocument();
  });
});

describe("Home labels the official KRA record (N1, 27 Oct 2026)", () => {
  it("says My performance is the stored monthly record, not the live dashboard", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/");
    await screen.findByLabelText("Current month");
    expect(screen.getByText(/Your official KRA record: the stored result of each monthly calculation and review/)).toBeInTheDocument();
  });
});

describe("Digital Marketing Home daily task summary", () => {
  it("shows only personal task counts and daily task-credit progress", async () => {
    server.use(signedInAs("Digital Marketing Executive"));
    server.use(http.get("*/api/v1/performance/daily/me/summary/", () => HttpResponse.json({
      date: "2027-01-02",
      tasks: { completed_on_day: 2, completed_month_to_date: 8, overdue_now: 1, open_now: 4 },
      task_credit_status: "AVAILABLE",
      task_kpis: [{
        kpi_code: "DM_TASKS",
        kpi_name: "Daily responsibility tasks",
        daily: {
          achievement_pct: "75.0000",
          task_count: 4,
          on_time_count: 3,
          late_count: 1,
          overdue_count: 0,
        },
        month_to_date: {
          achievement_pct: "70.0000",
          task_count: 10,
          on_time_count: 8,
          late_count: 2,
          overdue_count: 0,
        },
      }],
    })));
    renderApp("/");
    const card = await screen.findByRole("region", { name: "My today's performance" });
    await within(card).findByText("Completed on date");
    expect(within(card).getByText("Completed on date")).toBeInTheDocument();
    expect(within(card).getByText("Completed month-to-date")).toBeInTheDocument();
    expect(within(card).getByText("Open now")).toBeInTheDocument();
    expect(within(card).getByText("Overdue now")).toBeInTheDocument();
    expect(within(card).getByText("Daily responsibility tasks")).toBeInTheDocument();
    expect(within(card).getByText("Daily achievement")).toBeInTheDocument();
    expect(within(card).getByText("Month-to-date achievement")).toBeInTheDocument();
    expect(within(card).getByText("75.0%")).toBeInTheDocument();
    expect(within(card).getByText("70.0%")).toBeInTheDocument();
    expect(within(card).getByText(/official monthly KRA score is not shown/)).toBeInTheDocument();
  });
});
