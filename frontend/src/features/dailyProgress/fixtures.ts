/** Shared fixtures for the Daily progress tests: the real response shapes of
 * backend/apps/performance/daily_progress.py (decimal strings, already rounded). */

import { http, HttpResponse } from "msw";

import type {
  DailyCalendar,
  DailyClosedSnapshot,
  DailyClosedTaskKpi,
  DailyKpiLine,
  DailyProgressView,
  DailyTaskCreditComponent,
  DailyTaskCreditFigures,
  DailyTaskKpiLine,
  DailyUnsupportedLine,
} from "../../api/types";

import { server, signedInAs } from "../../test/server";

export const DAY = "2026-11-18";

export const target = {
  state: "CONFIGURED",
  source: "PLAN",
  override_id: null,
  basis: "PER_MONTH",
  value: "220000.000000",
  monthly_target: "220000.000000",
  note: "",
};

export function kpi(over: Partial<DailyKpiLine> = {}): DailyKpiLine {
  return {
    kpi_id: 1,
    kpi_code: "RM_R01",
    kpi_name: "SIP booked",
    metric_code: "RM_R01",
    support: "SUPPORTED",
    unit: "INR",
    direction: "HIGHER",
    target,
    status: "OK",
    total_eligible_units: "22.000000",
    weight: "1.000000",
    cumulative_units: "13.000000",
    daily_unit_target: "10000.000000",
    daily: {
      target: "10000.000000",
      actual: "8000.000000",
      achievement_pct: "80.0000",
      variance: "-2000.000000",
      na_reason: null,
    },
    month_to_date: {
      expected: "130000.000000",
      actual: "100000.000000",
      achievement_pct: "76.9231",
      variance: "-30000.000000",
      na_reason: null,
    },
    remark: null,
    can_remark: true,
    ...over,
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

export function unsupported(
  id: number,
  code: string,
  over: Partial<DailyUnsupportedLine> = {},
): DailyUnsupportedLine {
  return {
    kpi_id: id,
    kpi_code: `RM_U${id}`,
    kpi_name: `Unsupported line ${id}`,
    metric_code: "",
    support: "UNSUPPORTED",
    reason_code: code,
    reason: `backend sentence for ${code}`,
    target: null,
    remark: null,
    can_remark: true,
    ...over,
  };
}

export const calendar = (
  over: Partial<DailyCalendar> = {},
): DailyCalendar => ({
  calendar_code: "COMPANY",
  is_working_day: true,
  day_kind: "WORKING_DAY",
  calendar_class: "WORKING_DAY",
  weight: "1.000000",
  total_eligible_units: "22.000000",
  cumulative_units: "13.000000",
  leave_on_date: [],
  ...over,
});


/* -------------------------------------------------------------------------- */
/* Task-credit fixtures                                                       */
/* -------------------------------------------------------------------------- */

function taskComponent(
  over: Partial<DailyTaskCreditComponent> = {},
): DailyTaskCreditComponent {
  return {
    component_id: 31,
    label: "HR operations tasks",
    contribution_share: "1.000000",
    normalized_share: "1.000000",
    task_count: 3,
    applicable_count: 3,
    on_time_count: 2,
    late_count: 1,
    overdue_count: 0,
    excluded_count: 0,
    earned_credit: "2.250000",
    achievement_pct: "75.0000",
    ...over,
  };
}

function taskFigures(
  achievement: string,
  score: string,
  component: Partial<DailyTaskCreditComponent> = {},
): DailyTaskCreditFigures {
  return {
    achievement_pct: achievement,
    score_pct: score,
    components: [taskComponent(component)],
  };
}

export function taskKpi(
  over: Partial<DailyTaskKpiLine> = {},
): DailyTaskKpiLine {
  return {
    kpi_id: 9,
    kpi_code: "HR_TASK_01",
    kpi_name: "HR task completion",
    metric_code: "",
    support: "TASK_CREDITS",
    status: "CALCULATED",
    daily: taskFigures("75.0000", "75.0000"),
    month_to_date: taskFigures("70.0000", "70.0000", {
      task_count: 5,
      applicable_count: 5,
      on_time_count: 3,
      late_count: 2,
      overdue_count: 0,
      excluded_count: 0,
      earned_credit: "3.500000",
      achievement_pct: "70.0000",
    }),
    remark: null,
    can_remark: true,
    ...over,
  };
}

export function closedTaskKpi(): DailyClosedTaskKpi {
  return {
    kpi_id: 9,
    kpi_code: "HR_TASK_01",
    kpi_name: "HR task completion",
    metric_code: "",
    support: "TASK_CREDITS",
    status: "CALCULATED",
    daily: taskFigures("50.0000", "50.0000", {
      task_count: 2,
      applicable_count: 2,
      on_time_count: 1,
      late_count: 1,
      overdue_count: 0,
      excluded_count: 0,
      earned_credit: "1.500000",
      achievement_pct: "50.0000",
    }),
    month_to_date: taskFigures("60.0000", "60.0000", {
      task_count: 4,
      applicable_count: 4,
      on_time_count: 2,
      late_count: 2,
      overdue_count: 0,
      excluded_count: 0,
      earned_credit: "3.000000",
      achievement_pct: "60.0000",
    }),
    evidence: {
      daily: [
        {
          component_id: 31,
          task_id: 501,
          occurrence_id: null,
          business_date: DAY,
          reference: "HR-501",
          outcome: "ON_TIME",
          na_reason: null,
          credit: "1.000000",
          deadline_at: "2026-11-18T12:00:00+05:30",
          completed_at: "2026-11-18T11:30:00+05:30",
        },
      ],
      month_to_date: [],
    },
  };
}


/* -------------------------------------------------------------------------- */
/* Main view and snapshot fixtures                                            */
/* -------------------------------------------------------------------------- */

export function view(
  over: Partial<DailyProgressView> = {},
): DailyProgressView {
  return {
    date: DAY,
    is_today: false,
    formula_version: "daily-progress/1",
    employee: {
      id: 5,
      full_name: "Ravi RM",
      department: "RM",
    },
    plan: {
      state: "ACTIVE",
      name: "RM plan",
      version: 3,
      reason: "",
      version_id: 9,
    },
    calendar: calendar(),
    kpis: [kpi()],
    task_kpis: [],
    unsupported_kpis: [],
    generated_at: "2026-11-19T10:00:00+05:30",
    month_locked: false,
    closed_snapshot: null,
    snapshot_history: [],
    remark_history: [],
    ...over,
  };
}

export function closed(
  over: Partial<DailyClosedSnapshot> = {},
): DailyClosedSnapshot {
  return {
    revision: 2,
    captured_at: "2026-11-19T00:05:00+05:30",
    digest: "a".repeat(64),
    formula_version: "daily-progress/1",
    differs: false,
    differences: [],
    correction_reason: "",
    results: {
      kpis: [
        {
          kpi_code: "RM_R01",
          status: "OK",
          monthly_target: "220000.000000",
          daily: {
            target: "10000.000000",
            actual: "7000.000000",
            achievement_pct: "70.0000",
            variance: "-3000.000000",
            na_reason: null,
          },
          month_to_date: {
            expected: "130000.000000",
            actual: "99000.000000",
            achievement_pct: "76.1538",
            variance: "-31000.000000",
            na_reason: null,
          },
        },
      ],
      task_kpis: [],
      unsupported: [],
    },
    ...over,
  };
}

export function serveMe(
  body: DailyProgressView | (() => DailyProgressView),
  seen?: string[],
) {
  server.use(
    signedInAs("Relationship Manager"),
    http.get("*/api/v1/performance/daily/me/", ({ request }) => {
      seen?.push(
        new URL(request.url).searchParams.get("date") ?? "",
      );

      return HttpResponse.json(
        typeof body === "function" ? body() : body,
      );
    }),
  );
}