/** Leave policy labels. A value that was never configured is always "Not configured". */
import type { Consumption, EntitlementMethod, LapseRule, VersionStatus } from "./api";

export const NOT_CONFIGURED = "Not configured";

export const STATUS_LABEL: Record<VersionStatus, string> = { DRAFT: "Draft", ACTIVE: "Active", RETIRED: "Retired" };
export const STATUS_COLOR: Record<VersionStatus, "default" | "success" | "warning"> = {
  DRAFT: "warning", ACTIVE: "success", RETIRED: "default",
};

export const CONSUMPTION_OPTIONS: { value: Exclude<Consumption, "">; label: string }[] = [
  { value: "CHARGED", label: "Counts against balance" },
  { value: "NOT_CHARGED", label: "Does not count" },
];
export const ENTITLEMENT_OPTIONS: { value: Exclude<EntitlementMethod, "">; label: string }[] = [
  { value: "ANNUAL_UPFRONT", label: "Annual credit up front" },
  { value: "MONTHLY_ACCRUAL", label: "Monthly accrual" },
  { value: "MANUAL_VERIFIED", label: "Manual, verified credit" },
];
export const LAPSE_OPTIONS: { value: Exclude<LapseRule, "">; label: string }[] = [
  { value: "LAPSE_UNUSED_AT_YEAR_END", label: "Unused leave lapses at year end" },
  { value: "LAPSE_CARRIED_AFTER_EXPIRY", label: "Carried leave lapses after its expiry" },
  { value: "NO_LAPSE", label: "Nothing lapses" },
];

export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export const dayMonth = (month: number | null, day: number | null): string =>
  month && day ? `${day} ${MONTHS[month - 1] ?? month}` : NOT_CONFIGURED;

/** The last day of a leave year that starts on this month and day ("31 March" for 1 April;
 * "28 February (29 February in a leap year)" for 1 March), or null while the start is incomplete. */
export function yearEndDay(startMonth: number | null | undefined, startDay: number | null | undefined): string | null {
  if (!startMonth || !startDay) return null;
  const ends = [2023, 2024].map((y) => {
    const d = new Date(Date.UTC(y, startMonth - 1, startDay - 1));
    return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
  });
  return ends[0] === ends[1] ? ends[0] : `${ends[0]} (${ends[1]} in a leap year)`;
}

/** The boundary rule for a leave-year configuration's end date, with the day it implies. */
export function yearEndRule(startMonth: number | null | undefined, startDay: number | null | undefined): string {
  const day = yearEndDay(startMonth, startDay);
  return "A leave-year configuration must end at the normal end of its own leave year"
    + (day ? ` (${day})` : " (set the year start to see the day)")
    + ". A mid-year change needs a separate approved process.";
}

const ACTIONS: Record<string, string> = {
  created: "Draft created", updated: "Draft edited", discarded: "Draft discarded", activated: "Activated",
  end_dated: "End date set", retired: "Retired",
};
/** "leave.policy_activated" -> "Activated"; unknown actions are shown readable, never hidden. */
export function actionLabel(action: string): string {
  const key = action.split(/[._]/).slice(-1)[0];
  const tail = action.replace(/^leave\.(policy|year)_/, "");
  return ACTIONS[action] ?? ACTIONS[tail] ?? ACTIONS[key] ?? action.replace(/[._]/g, " ");
}
