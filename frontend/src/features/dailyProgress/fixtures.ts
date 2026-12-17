/** Shared fixtures for the Daily progress tests: the real response shapes of
 * backend/apps/performance/daily_progress.py (decimal strings, already rounded). */
import { http, HttpResponse } from "msw";

import type { DailyCalendar, DailyClosedSnapshot, DailyKpiLine, DailyProgressView, DailyUnsupportedLine } from "../../api/types";
import { server, signedInAs } from "../../test/server";

export const DAY = "2026-11-18";

export const target = { state: "CONFIGURED", source: "PLAN", override_id: null, basis: "PER_MONTH", value: "220000.000000", monthly_target: "220000.000000", note: "" };

export function kpi(over: Partial<DailyKpiLine> = {}): DailyKpiLine {
  return {
    kpi_id: 1, kpi_code: "RM_R01", kpi_name: "SIP booked", metric_code: "RM_R01", support: "SUPPORTED", unit: "INR", direction: "HIGHER",
    target, status: "OK", total_eligible_units: "22.000000", weight: "1.000000", cumulative_units: "13.000000", daily_unit_target: "10000.000000",
    daily: { target: "10000.000000", actual: "8000.000000", achievement_pct: "80.0000", variance: "-2000.000000", na_reason: null },
    month_to_date: { expected: "130000.000000", actual: "100000.000000", achievement_pct: "76.9231", variance: "-30000.000000", na_reason: null },
    remark: null, can_remark: true, ...over,
  };
}

export const REASONS: [string, string][] = [
  ["MONTH_ONLY_MEASURE", "Measured for the whole month only"],
  ["NOT_ADDITIVE_RATIO_OR_PERCENT", "A ratio or percentage"],
  ["LOWER_IS_BETTER", "A lower-is-better measure"],
  ["TASK_CREDIT_KPI", "Scored from task credits"],
  ["MIS_ENTERED_ACTUAL", "entered once a month by MIS"],
  ["HR_ENTERED_SCORE", "Scored by HR for the month"],
  ["NO_SYSTEM_METRIC", "No system metric measures this line"],
  ["UNKNOWN_METRIC", "not registered"],
];

export function unsupported(id: number, code: string, over: Partial<DailyUnsupportedLine> = {}): DailyUnsupportedLine {
  return {
    kpi_id: id, kpi_code: `RM_U${id}`, kpi_name: `Unsupported line ${id}`, metric_code: "", support: "UNSUPPORTED", reason_code: code,
    reason: `backend sentence for ${code}`, target: null, remark: null, can_remark: true, ...over,
  };
}

export const calendar = (over: Partial<DailyCalendar> = {}): DailyCalendar => ({
  calendar_code: "COMPANY", is_working_day: true, day_kind: "WORKING_DAY", calendar_class: "WORKING_DAY", weight: "1.000000",
  total_eligible_units: "22.000000", cumulative_units: "13.000000", leave_on_date: [], ...over,
});

export function view(over: Partial<DailyProgressView> = {}): DailyProgressView {
  return {
    date: DAY, is_today: false, formula_version: "daily-progress/1", employee: { id: 5, full_name: "Ravi RM", department: "RM" },
    plan: { state: "ACTIVE", name: "RM plan", version: 3, reason: "", version_id: 9 }, calendar: calendar(), kpis: [kpi()], unsupported_kpis: [],
    generated_at: "2026-11-19T10:00:00+05:30", month_locked: false, closed_snapshot: null, snapshot_history: [], remark_history: [], ...over,
  };
}

export function closed(over: Partial<DailyClosedSnapshot> = {}): DailyClosedSnapshot {
  return {
    revision: 2, captured_at: "2026-11-19T00:05:00+05:30", digest: "a".repeat(64), formula_version: "daily-progress/1", differs: false, differences: [],
    correction_reason: "", results: {
      kpis: [{
        kpi_code: "RM_R01", status: "OK", monthly_target: "220000.000000",
        daily: { target: "10000.000000", actual: "7000.000000", achievement_pct: "70.0000", variance: "-3000.000000", na_reason: null },
        month_to_date: { expected: "130000.000000", actual: "99000.000000", achievement_pct: "76.1538", variance: "-31000.000000", na_reason: null },
      }], unsupported: [],
    }, ...over,
  };
}

export function serveMe(body: DailyProgressView | (() => DailyProgressView), seen?: string[]) {
  server.use(
    signedInAs("Relationship Manager"),
    http.get("*/api/v1/performance/daily/me/", ({ request }) => {
      seen?.push(new URL(request.url).searchParams.get("date") ?? "");
      return HttpResponse.json(typeof body === "function" ? body() : body);
    }),
  );
}

