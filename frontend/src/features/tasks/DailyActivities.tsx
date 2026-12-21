import { Alert, Button, Chip, Stack, Tooltip, Typography } from "@mui/material";
import { CancelledError, useQueries } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { tasksApi } from "../../api/endpoints";
import type { CompletionResult, DailyActivity, TaskStatus } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { Countdown } from "../../components/Countdown";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText, formatTimeIST } from "../../components/DateTimeText";
import { STATUS_LABEL } from "./labels";
import { SlaStateChip } from "./SlaBadge";

export const RESULT_LABEL: Record<CompletionResult, string> = {
  ON_TIME: "Completed on time", LATE: "Completed late", NO_DEADLINE: "Completed",
};

export function ResultChip({ result }: { result: CompletionResult | null }) {
  if (!result) return null;
  return <Chip size="small" color={result === "LATE" ? "error" : "success"} label={RESULT_LABEL[result]} />;
}

function timeIST(value: string | null) {
  return value ? formatTimeIST(value) : "—";
}

/** Read-only flag (approved S4/S5): the resolution SLA was already overdue when the scheduler
 * generated the task, so the lateness is system-caused. Never changes the task's status. */
export function ArrivedOverdueChip() {
  return (
    <Tooltip title="Generated after its SLA deadline had already passed (system-caused)" describeChild>
      <Chip size="small" color="warning" variant="outlined" label="Arrived overdue" tabIndex={0} />
    </Tooltip>
  );
}

type ScheduledFields = Pick<DailyActivity, "scheduled_start" | "scheduled_at" | "sla_start_at" | "arrived_overdue">;

/** Approved S6: the scheduled occurrence time, then the effective SLA start only when it has
 * started and differs (a hold moved it, or a dependency started it later), then the arrival
 * flag. A server without the scheduling fix sends only scheduled_start, shown as before. */
export function ScheduledCell({ activity, timeOnly = false }: { activity: ScheduledFields; timeOnly?: boolean }) {
  const scheduled = activity.scheduled_at ?? activity.scheduled_start;
  const show = (value: string) => (timeOnly ? formatTimeIST(value) : <DateTimeText value={value} />);
  const slaStart = activity.sla_start_at;
  const differs = !!slaStart && !!scheduled && Date.parse(slaStart) !== Date.parse(scheduled);
  return (
    <Stack spacing={0.5} sx={{ alignItems: "flex-start" }}>
      <span>{scheduled ? show(scheduled) : "—"}</span>
      {differs && <Typography variant="caption" color="text.secondary">SLA start {show(slaStart)}</Typography>}
      {activity.arrived_overdue === true && <ArrivedOverdueChip />}
    </Stack>
  );
}

/** The Tasks page filters that also narrow the scheduled-responsibility table. `responsibility` is a
 * Responsibility id. Priority is not here: a generated activity carries none. */
export interface ActivityFilters { search: string; status: string; responsibility: string; from: string; to: string }
export const NO_ACTIVITY_FILTERS: ActivityFilters = { search: "", status: "", responsibility: "", from: "", to: "" };

export const activityFiltersActive = (f: ActivityFilters) => Object.values(f).some((v) => v !== "");

/** Every active filter must match (AND). Dates compare the occurrence day (YYYY-MM-DD), both ends inclusive. */
export function filterActivities(rows: DailyActivity[], f: ActivityFilters): DailyActivity[] {
  const needle = f.search.trim().toLowerCase();
  return rows.filter((a) => {
    if (f.responsibility && String(a.responsibility?.id ?? "") !== f.responsibility) return false;
    if (f.status && a.status !== (f.status as TaskStatus)) return false;
    if (needle && ![a.title, a.reference, a.responsibility?.name ?? "", a.responsibility?.code ?? ""].some((t) => t.toLowerCase().includes(needle))) return false;
    if (f.from && (!a.occurrence_date || a.occurrence_date < f.from)) return false;
    if (f.to && (!a.occurrence_date || a.occurrence_date > f.to)) return false;
    return true;
  });
}

/** The business day (IST) as YYYY-MM-DD, for any instant (Asia/Kolkata has no daylight saving). */
export const todayIST = (now: Date = new Date()) => now.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

/**
 * Operational cap of the date filter. The daily-activities API answers ONE day per request
 * (`?date=`), so a range costs one request per day. 92 days (about a quarter) keeps a range to a
 * bounded number of small requests. A longer range is never cut silently: it is refused with a
 * message asking to narrow it, and only an open "To" (which has no natural start) shows the
 * latest 92 days up to that date, with a notice saying so.
 */
export const MAX_DAYS = 92;
const DAY_MS = 86_400_000;
const dayNumber = (day: string) => Math.round(Date.parse(`${day}T00:00:00Z`) / DAY_MS);
const addDays = (day: string, n: number) => new Date((dayNumber(day) + n) * DAY_MS).toISOString().slice(0, 10);
const longDate = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

export interface ActivityWindow {
  /** The days to request: `undefined` means "today" (no date parameter). */
  days: (string | undefined)[];
  /** Shown with the table: what the window covers, or why nothing is requested. */
  notice: string | null;
  /** True when the range is refused (too long): nothing is requested and nothing is shown. */
  refused: boolean;
}

/**
 * Which days to read for a From / To filter on OCCURRENCE dates (both ends inclusive, IST days):
 *  - none: today (as before);
 *  - From and To: every day from From to To;
 *  - From only: From up to today (scheduled work is generated on the day it is due, so later days
 *    hold nothing yet; a From after today reads just that day);
 *  - To only: the days up to To, at most MAX_DAYS of them (noticed).
 */
export function activityWindow(from: string, to: string, today = todayIST()): ActivityWindow {
  if (!from && !to) return { days: [undefined], notice: null, refused: false };
  let start = from;
  let end = to;
  let notice: string | null = null;
  if (!end) {
    end = from > today ? from : today;
    notice = from > today ? `Scheduled work is generated on the day it is due, so nothing exists after ${longDate(today)} yet.` : null;
  }
  if (!start) {
    start = addDays(end, -(MAX_DAYS - 1));
    notice = `Showing the ${MAX_DAYS} days up to ${longDate(end)}. Set From to look further back.`;
  }
  if (start > end) return { days: [], notice: "From is after To, so no day matches.", refused: false };
  const span = dayNumber(end) - dayNumber(start) + 1;
  if (span > MAX_DAYS) {
    return { days: [], notice: `That range is ${span} days. Scheduled responsibilities are read one day at a time, so choose at most ${MAX_DAYS} days.`, refused: true };
  }
  const days: string[] = [];
  for (let d = start; d <= end; d = addDays(d, 1)) days.push(d);
  return { days, notice, refused: false };
}

/** At most this many daily requests are in flight at once (a 92-day range is read in small waves). */
export const MAX_CONCURRENT_DAYS = 4;
/** Past days are re-read only after this long (they rarely change; never on a timer or window focus). */
export const PAST_DAY_STALE_MS = 5 * 60_000;
/** Today's list keeps the original one-minute refresh. */
export const TODAY_REFRESH_MS = 60_000;

/**
 * A tiny shared queue: at most MAX_CONCURRENT_DAYS daily requests are in flight at once for the whole
 * page, however many days are wanted and however often the range changes.
 */
let running = 0;
const waiting: (() => void)[] = [];
async function withSlot<T>(job: () => Promise<T>): Promise<T> {
  if (running >= MAX_CONCURRENT_DAYS) await new Promise<void>((resolve) => waiting.push(resolve));
  else running += 1;
  try {
    return await job();
  } finally {
    const next = waiting.shift();
    if (next) next(); // hand the slot on
    else running -= 1;
  }
}

/**
 * The signed-in user's activities for today, or for the days a date filter covers (shared by the
 * table and the responsibility filter).
 *  - Bounded concurrency: every day goes through the queue above, so a 92-day range is read in
 *    small waves, never as 92 simultaneous requests.
 *  - One cache entry per date (a range that includes today shares the "today" entry), so a date is
 *    never requested twice, also not by the table and the responsibility filter together.
 *  - Only today refreshes every minute. Past days are cached (stale after PAST_DAY_STALE_MS) and are
 *    not refetched on a timer, on focus or on reconnect.
 *  - Changing the range drops the old observers; a day that is still queued then never starts (its
 *    request is cancelled before it is sent), and answers that arrive late only fill the cache.
 */
export function useDailyActivities(from = "", to = "") {
  const today = todayIST();
  const window = activityWindow(from, to, today);
  const results = useQueries({
    queries: window.days.map((day) => {
      const isToday = day === undefined || day === today;
      return {
        queryKey: ["daily-activities", isToday ? "today" : day],
        queryFn: ({ signal }: { signal: AbortSignal }) =>
          withSlot(() => {
            if (signal.aborted) throw new CancelledError({ silent: true });
            return tasksApi.dailyActivities(day);
          }),
        refetchInterval: isToday ? TODAY_REFRESH_MS : (false as const),
        staleTime: isToday ? 0 : PAST_DAY_STALE_MS,
        refetchOnWindowFocus: isToday,
        refetchOnReconnect: isToday,
      };
    }),
  });
  // one task is shown once, even when several days return it (today's list also carries open work over)
  const seen = new Set<number>();
  const activities = results.flatMap((r) => r.data?.activities ?? []).filter((a) => !seen.has(a.task_id) && !!seen.add(a.task_id));
  const loaded = results.filter((r) => r.data);
  return {
    data: loaded.length > 0 || window.days.length === 0 ? { date: loaded[0]?.data?.date ?? "", server_time: loaded[0]?.data?.server_time ?? "", activities } : undefined,
    error: results.find((r) => r.error)?.error ?? null,
    isFetching: results.some((r) => r.isFetching),
    dataUpdatedAt: Math.max(0, ...results.map((r) => r.dataUpdatedAt)),
    window,
  };
}

/** Phase 5.1: today's activities generated by the scheduler for me. Signing in only reads them;
 * start, deadline, SLA state and on-time / late all come from the backend. */
export function DailyActivities({ filters = NO_ACTIVITY_FILTERS }: { filters?: ActivityFilters }) {
  const navigate = useNavigate();
  const { data, error, isFetching, dataUpdatedAt, window: dateWindow } = useDailyActivities(filters.from, filters.to);
  const columns: Column<DailyActivity>[] = [
    { key: "activity", header: "Activity", render: (a) => <Stack><strong>{a.responsibility?.name ?? a.title}</strong><Typography variant="caption" color="text.secondary">{a.reference}</Typography></Stack> },
    { key: "start", header: "Scheduled", render: (a) => <ScheduledCell activity={a} timeOnly /> },
    { key: "deadline", header: "Deadline", render: (a) => a.deadline ? timeIST(a.deadline) : "No deadline" },
    { key: "status", header: "Status", render: (a) => STATUS_LABEL[a.status] },
    { key: "sla", header: "SLA", render: (a) => <SlaStateChip state={a.sla_state} /> },
    { key: "remaining", header: "Remaining", render: (a) => a.remaining_seconds === null ? "—" : <Countdown remainingSeconds={a.remaining_seconds} receivedAt={dataUpdatedAt} /> },
    { key: "completed", header: "Completed at", render: (a) => a.completed_at ? <Stack spacing={0.5}><DateTimeText value={a.completed_at} /><ResultChip result={a.completion_result} /></Stack> : "—" },
    { key: "open", header: "", render: (a) => <Button size="small" onClick={() => navigate(`/tasks/${a.task_id}`)}>Open</Button> },
  ];
  const all = data?.activities ?? [];
  const rows = filterActivities(all, filters);
  // a date filter always narrows: the range, not today's list, decides what is shown
  const narrowed = activityFiltersActive(filters) && (all.length > 0 || !!filters.from || !!filters.to);
  return (
    <>
      <ApiErrorAlert error={error} />
      {(filters.from || filters.to) && (
        <Stack spacing={0.5}>
          <Typography variant="caption" color="text.secondary" component="p">
            For scheduled responsibilities the date filter means the day each one occurs (From and To included), not when it was created.
          </Typography>
          {dateWindow.notice && (
            <Alert severity={dateWindow.refused ? "warning" : "info"} role="status">{dateWindow.notice}</Alert>
          )}
        </Stack>
      )}
      <DataTable caption="Daily / scheduled responsibilities" columns={columns} rows={rows} getRowId={(a) => a.task_id}
        loading={isFetching} total={rows.length} page={0} onPageChange={() => undefined}
        emptyMessage={narrowed ? "No scheduled responsibilities match these filters." : "No daily activities have been generated for you today."} />
    </>
  );
}
