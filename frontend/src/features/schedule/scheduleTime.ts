/** P3/P4 (27 Oct 2026): IST helpers for My Schedule. Times the RM types are IST wall-clock times
 * and are sent with an explicit +05:30 offset, so the browser's own time zone never matters. */
import type { StatusTone } from "../../components/StatusChip";

const dateFmt = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" });
const timeFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

/** YYYY-MM-DD of an instant, in IST. */
export const istDate = (iso: string | Date) => dateFmt.format(typeof iso === "string" ? new Date(iso) : iso);
/** HH:MM of an instant, in IST (24-hour). */
export const istTime = (iso: string) => timeFmt.format(new Date(iso));
/** An IST date + time typed by the user, as an ISO string with the IST offset. */
export const toIstIso = (date: string, time: string) => `${date}T${time}:00+05:30`;
/** The ISO end of a booking that starts at date/time and lasts `minutes`. */
export function endIso(date: string, time: string, minutes: number): string {
  const end = new Date(new Date(toIstIso(date, time)).getTime() + minutes * 60_000);
  return toIstIso(istDate(end), timeFmt.format(end));
}
export const durationMinutes = (startIso: string, endIsoValue: string) =>
  Math.round((new Date(endIsoValue).getTime() - new Date(startIso).getTime()) / 60_000);

/** First and last IST day of the month containing `day` (YYYY-MM-DD). */
export function monthRange(day: string): { from: string; to: string } {
  const [y, m] = day.split("-").map(Number);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const mm = String(m).padStart(2, "0");
  return { from: `${y}-${mm}-01`, to: `${y}-${mm}-${String(last).padStart(2, "0")}` };
}

/** The first day of the month `delta` months away from `day`. */
export function shiftMonth(day: string, delta: number): string {
  const [y, m] = day.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-01`;
}

/** Calendar cells (Monday first) for the month of `day`: dates or null padding. */
export function monthCells(day: string): (string | null)[] {
  const { from, to } = monthRange(day);
  const first = new Date(`${from}T12:00:00Z`);
  const pad = (first.getUTCDay() + 6) % 7;
  const days = Number(to.slice(8));
  const cells: (string | null)[] = Array(pad).fill(null);
  for (let d = 1; d <= days; d += 1) cells.push(`${from.slice(0, 8)}${String(d).padStart(2, "0")}`);
  while (cells.length % 7) cells.push(null);
  return cells;
}

export const MODE_LABEL: Record<string, string> = { IN_PERSON: "In person", VIDEO: "Video", TELEPHONIC: "Telephonic" };
export const STATUS_LABEL: Record<string, string> = { SCHEDULED: "Scheduled", COMPLETED: "Completed", CANCELLED: "Cancelled", FILED: "Held and filed" };
/** P7 (design review): the colour of each status pill (the label always carries the meaning). */
export const STATUS_TONE: Record<string, StatusTone> = { SCHEDULED: "info", COMPLETED: "success", FILED: "success", CANCELLED: "neutral" };
export const DURATIONS = [15, 30, 45, 60, 90, 120, 180, 240];
export const SCHEDULE_KEY = ["my-schedule"];
