import type { KraAnnualExclusion, KraEmployeeState } from "../../api/types";

export const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December"] as const;
export const monthName = (month: number) => MONTH_NAMES[month - 1] ?? String(month);
export const monthShort = (month: number) => monthName(month).slice(0, 3);

export const STATE_LABEL: Record<KraEmployeeState, string> = {
  PROVISIONAL: "Provisional",
  PENDING_REVIEW: "Under review – score pending",
  FINALIZED: "Finalized",
};

export const EXCLUSION_LABEL: Record<KraAnnualExclusion, string> = {
  NO_RECORD: "No result",
  NOT_FINALIZED: "Not finalized yet",
  LEGACY_SCALE: "Earlier 0–100 scale",
  NOTHING_APPLICABLE: "Nothing applicable",
};

export const STATUS_LABEL: Record<string, string> = {
  DRAFT: "Draft",
  CALCULATED: "Calculated",
  UNDER_REVIEW: "Under review",
  FINALIZED: "Finalized",
};

/** Stored values keep 6 decimals; reports and screens show 2 (section 13). */
export function points(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(2) : "—";
}

/** A KRA line's maximum points: two decimals as before (3.00, 0.50), three only when the weight
 * truly needs them (0.125). Never rounds: a weight of 0.125 must not read 0.13. */
export function weightPoints(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const twoPlaces = number.toFixed(2);
  return Number(twoPlaces) === number ? twoPlaces : number.toFixed(3);
}

/** The KRA scale is fixed at 10 points (section 13). */
export const KRA_SCALE = 10;

/** HR / Admin labels for the engine's N/A codes (apps/performance/kra_engine.py NA). */
export const NA_REASON_LABEL: Record<string, string> = {
  NO_APPLICABLE_TASKS: "No applicable tasks this month",
  AWAITING_HR_ENTRY: "Awaiting HR score",
  HR_MARKED_NA: "Marked not applicable by HR",
  ALL_COMPONENTS_NA: "All components not applicable",
  APPROVED_LEAVE: "Approved leave",
  BEFORE_JOINING: "Before joining",
  RESPONSIBILITY_DEACTIVATED: "Responsibility deactivated",
  GAP_SYSTEM_ISSUE: "Confirmed system issue",
  GAP_UNDECIDED: "Generation gap not decided",
};
export const naReasonLabel = (code: string) => (code ? NA_REASON_LABEL[code] ?? code : "Not applicable");

export const SCOPE_LABEL: Record<string, string> = { COMPONENT: "Component", KPI: "KPI", OVERALL: "Whole month" };
export const GAP_DECISIONS: [string, string][] = [
  ["SYSTEM_ISSUE_EXCLUDE", "Confirmed system issue (excluded)"],
  ["EMPLOYEE_RESPONSIBLE", "Employee responsible (counts)"],
];
/** Minimum length of HR's reason for marking a component not applicable (backend rule). */
export const NA_REASON_MIN_LENGTH = 15;
