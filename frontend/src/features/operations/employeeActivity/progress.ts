import type { ActivityTarget } from "./api";

/** Whole-number percentage; null when there is no target. A missing target is never treated as 0. */
export function percent(actual: number, target: number | null): number | null {
  return target === null || target <= 0 ? null : Math.round((actual / target) * 100);
}

const REASON: Record<string, string> = {
  NO_ACTIVE_PLAN: "No active KRA plan for these dates", NOT_IN_PLAN: "Not part of the employee's KRA plan",
  PLACEHOLDER: "The target is not confirmed yet", NO_TARGET_VALUE: "No target is set",
  MONTHLY_TARGET_ONLY: "Only a monthly target is set", NO_WORKING_DAYS: "No working day in these dates", FUTURE: "These dates have not started",
};

/** Why a target is missing (undefined when there is one). */
export function targetNote(target: ActivityTarget): string | undefined {
  return target.value === null ? (REASON[target.state] ?? "No target is available") : undefined;
}

/** "Asha R Verma" -> "AV". */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/);
  return ((words[0]?.[0] ?? "") + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
}
