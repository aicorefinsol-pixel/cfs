/** Daily KRA progress: plain-words labels for the backend's codes. Numbers are never computed here:
 * the API sends decimal strings already rounded for display; these helpers only trim and group TEXT. */
import type { DailyCalendar, DailyKpiStatus, DailyLeaveFact, DailyPlanState } from "../../api/types";

const NONE = "-";

/** "1250.000000" -> "1250", "0.500000" -> "0.5". String work only: no float conversion. */
export function plainNumber(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return NONE;
  const text = value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
  return text === "" || text === "-" ? "0" : text;
}

/** Indian digit grouping (12,34,567) of the integer part, applied to the text only. */
function group(text: string): string {
  const negative = text.startsWith("-");
  const [whole, fraction] = (negative ? text.slice(1) : text).split(".");
  const head = whole.length > 3
    ? `${whole.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${whole.slice(-3)}`
    : whole;
  return `${negative ? "-" : ""}${head}${fraction ? `.${fraction}` : ""}`;
}

/** An amount or count in the KPI's unit: INR gets a rupee sign, COUNT stays a plain number. */
export function amount(value: string | null | undefined, unit?: string): string {
  if (value === null || value === undefined || value === "") return NONE;
  const text = group(plainNumber(value));
  return unit === "INR" ? `₹ ${text}` : text;
}

export function percent(value: string | null | undefined): string {
  return value === null || value === undefined || value === "" ? NONE : `${plainNumber(value)}%`;
}

export const KPI_STATUS_LABEL: Record<DailyKpiStatus, string> = {
  OK: "Calculated",
  NO_ELIGIBLE_UNITS: "Not applicable",
  TARGET_NOT_CONFIGURED: "Target not set",
  ACTUAL_NOT_AVAILABLE: "Actual not available",
};

export const KPI_STATUS_EXPLANATION: Record<DailyKpiStatus, string> = {
  OK: "",
  NO_ELIGIBLE_UNITS:
    "Not applicable: there are no eligible working days left in this month (leave, weekly offs, holidays or employment dates remove them all), so there is no daily target to divide the monthly target into.",
  TARGET_NOT_CONFIGURED:
    "The monthly target for this line is not configured in the approved KRA plan, so no daily target can be worked out.",
  ACTUAL_NOT_AVAILABLE:
    "The verified actual for this line is not available for the day or the month to date, so the achievement is not shown.",
};

export const PLAN_STATE_LABEL: Record<DailyPlanState, string> = {
  ACTIVE: "Active KRA plan",
  NO_PLAN: "No KRA plan",
  AMBIGUOUS_ROLE: "Role is ambiguous",
  NOT_KRA: "Not a KRA role",
};

/** Every reason code the backend (apps/performance/daily_progress.py) can return for a line that has
 * no daily formula, in plain words. The backend's own sentence is shown beneath as detail. */
export const UNSUPPORTED_REASON_LABEL: Record<string, string> = {
  MONTH_ONLY_MEASURE: "Measured for the whole month only. This figure cannot be truthfully worked out for a single day, so it has no daily target.",
  NOT_ADDITIVE_RATIO_OR_PERCENT: "A ratio or percentage. It does not add up day by day, so a monthly target cannot be split into daily shares.",
  LOWER_IS_BETTER: "A lower-is-better measure. A cumulative daily target makes no sense for it, so it is judged in the monthly KRA only.",
  TASK_CREDIT_KPI: "Scored from task credits in the monthly KRA. There is no approved daily formula for it.",
  MIS_ENTERED_ACTUAL: "The actual is entered once a month by MIS, so there is no daily actual.",
  HR_ENTERED_SCORE: "Scored by HR for the month, so there is no daily value.",
  NO_SYSTEM_METRIC: "No system metric measures this line, so there is nothing to show day by day.",
  UNKNOWN_METRIC: "The system metric behind this line is not registered, so it cannot be shown.",
};

export const CALENDAR_CLASS_LABEL: Record<string, string> = {
  WEEKLY_OFF: "weekly off",
  NON_WORKING_SATURDAY: "non-working Saturday",
  PUBLIC_HOLIDAY: "company holiday",
  SPECIAL_WORKING_DAY: "special working day",
  WORKING_DAY: "working day",
};

/** Why the date has the weight it has, in words, from exactly what the API returned. */
export function dayExplanation(calendar: DailyCalendar): string {
  const weight = plainNumber(calendar.weight);
  switch (calendar.day_kind) {
    case "WORKING_DAY":
      return `Ordinary working day: counts as ${weight} eligible day.`;
    case "HALF_DAY_LEAVE":
      return `Approved half-day leave: counts as ${weight} eligible day, so the daily target is half a normal day.`;
    case "FULL_DAY_LEAVE":
      return `Approved full-day leave: counts as ${weight} eligible days, so there is no daily target for this date.`;
    case "NOT_EMPLOYED":
      return `Not employed on this date (before joining or after leaving): counts as ${weight}, so there is no daily target.`;
    case "NON_WORKING_DAY": {
      const kind = CALENDAR_CLASS_LABEL[calendar.calendar_class] ?? "non-working day";
      return `Not a working day (${kind}): counts as ${weight}, so there is no daily target for this date.`;
    }
    default:
      return `Counts as ${weight} eligible day.`;
  }
}

const SLOT_LABEL: Record<string, string> = { FULL: "full day", FIRST_HALF: "first half", SECOND_HALF: "second half" };

export function leaveFactText(fact: DailyLeaveFact): string {
  if (fact.source === "LEAVE_REQUEST_DAY") {
    return `Approved leave (${SLOT_LABEL[String(fact.slot)] ?? String(fact.slot ?? "")}), request ${String(fact.request_id ?? "")}`;
  }
  return `Approved leave ${fact.start ?? ""} to ${fact.end ?? ""} (performance leave record)`;
}

/** The label of a snapshot difference field, e.g. "mtd_actual" -> "Month-to-date actual". */
const FIELD_LABEL: Record<string, string> = {
  presence: "Line present in the plan",
  status: "Status",
  monthly_target: "Monthly target",
  total_eligible_units: "Total eligible days in the month",
  weight: "Eligibility of the day",
  daily_unit_target: "Target per eligible day",
  daily_target: "Daily target",
  daily_actual: "Daily actual",
  daily_achievement_pct: "Daily achievement",
  daily_variance: "Daily variance",
  mtd_expected: "Month-to-date expected",
  mtd_actual: "Month-to-date actual",
  mtd_achievement_pct: "Month-to-date achievement",
  mtd_variance: "Month-to-date variance",
  date_weight: "Eligibility of a date in the month",
  source_records: "A source record changed",
};
export const differenceFieldLabel = (field: string) => FIELD_LABEL[field] ?? field;

export function differenceValue(value: unknown): string {
  if (value === null || value === undefined) return NONE;
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") {
    const o = value as Record<string, unknown>;
    return `weight ${plainNumber(String(o.weight ?? ""))} (${String(o.kind ?? "")})`;
  }
  const text = String(value);
  return /^-?\d+(\.\d+)?$/.test(text) ? plainNumber(text) : text;
}
