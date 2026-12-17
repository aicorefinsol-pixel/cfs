/** RM daily KPI tracker: shared query, labels and presentation pieces (24 Oct 2026).
 * Used by the Home widget and My dashboard. Every number, target and status is the backend's
 * (GET /crm/dashboard/me/day/); nothing here computes or invents a target. */
import InfoOutlinedIcon from "@mui/icons-material/InfoOutlined";
import { Box, Chip, LinearProgress, Paper, Skeleton, Stack, Tooltip, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import type { RmDayMetric, RmDayStatus, RmDaySummary } from "../../api/types";

/** Today in IST (the company's business date): the shared helper, re-exported for this module's users. */
export { istToday } from "../../app/businessDate";

export const rmDayKey = (date: string) => ["rm-dashboard-day", date] as const;

/** null = this login has no employee record (404 no_employee_record). One cache entry per date,
 * shared by the Home widget and My dashboard, so the same day is never fetched twice. */
export function useRmDay(date: string) {
  return useQuery({
    queryKey: rmDayKey(date),
    queryFn: async (): Promise<RmDaySummary | null> => {
      try {
        return await crmApi.myDay(date);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404 && error.code === "no_employee_record") return null;
        throw error;
      }
    },
    staleTime: 60_000,
  });
}

/** Short, human-readable names (the backend label stays available as the tooltip). */
export const METRIC_NAME: Record<string, string> = {
  RM_R01: "SIP booked", RM_R02: "Lumpsum booked", RM_R03: "Insurance premium", RM_R04: "Loan disbursed",
  RM_R05: "Meeting-to-closure", RM_R06: "Stale pipeline", RM_R07: "New clients", RM_R08: "Outbound calls",
  RM_R09: "Digital lead follow-up", RM_R10: "Lead response in 2 working hours", RM_R11: "Qualifying meetings",
  RM_R12: "IAP sessions", RM_R13: "Portfolio reviews", RM_R14: "Cross-sell", RM_R15: "Same-day CRM update",
  RM_R16: "Client data completeness",
};
export const metricName = (m: Pick<RmDayMetric, "code" | "label">) => METRIC_NAME[m.code] ?? m.label;

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const plain = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });

/** Formats a backend decimal string in the metric's unit; "—" when there is no value. */
export function formatValue(value: string | null | undefined, unit: string): string {
  if (value === null || value === undefined) return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  if (unit === "INR") return inr.format(n);
  if (unit === "PERCENT") return `${plain.format(n)}%`;
  return plain.format(n);
}

type ChipColor = "default" | "success" | "info" | "warning" | "error";
export const STATUS: Record<RmDayStatus, { label: string; color: ChipColor; help?: string }> = {
  ACHIEVED: { label: "Achieved", color: "success" },
  WITHIN_TARGET: { label: "Within target", color: "success", help: "Lower is better: at or under the target." },
  IN_PROGRESS: { label: "In progress", color: "info" },
  NOT_STARTED: { label: "Not started", color: "default" },
  BELOW_TARGET: { label: "Below target", color: "warning" },
  ABOVE_TARGET: { label: "Above target", color: "warning", help: "Lower is better: currently above the target." },
  NOT_APPLICABLE: { label: "Not applicable", color: "default", help: "Nothing to measure yet (for example, no cases due)." },
  TARGET_NOT_CONFIGURED: { label: "No active target", color: "default", help: "Measured, but no active KRA target applies. Targets come only from an active KRA plan or an HR-set employee target." },
  NOT_MEASURED_FOR_DAY: { label: "Month to date only", color: "default" },
  NOT_A_WORKING_DAY: { label: "Not a working day", color: "default", help: "A holiday or weekly off on the company calendar: no daily target." },
  NOT_EMPLOYED: { label: "Not employed on this date", color: "default" },
  MONTHLY_TARGET_ONLY: { label: "Monthly target", color: "default", help: "This KPI's target is set for the month, not per day." },
  NO_ELIGIBLE_WORKING_DAYS: { label: "No working days yet", color: "default", help: "No eligible working day so far this month." },
};

export function StatusChip({ status, help }: { status: RmDayStatus; help?: string }) {
  const s = STATUS[status];
  const chip = <Chip size="small" label={s.label} color={s.color} variant={s.color === "default" ? "outlined" : "filled"} sx={{ fontWeight: 600 }} />;
  const tip = help ?? s.help;
  return tip ? <Tooltip title={tip} arrow><span>{chip}</span></Tooltip> : chip;
}

/** Determinate bar; the number may exceed 100 % but the bar stops at the end. */
export function Progress({ pct, label }: { pct: string | null; label: string }) {
  if (pct === null) return null;
  const n = Number(pct);
  return (
    <Stack spacing={0.5}>
      <LinearProgress variant="determinate" value={Math.max(0, Math.min(100, n))} aria-label={`${label} progress`}
        color={n >= 100 ? "success" : "primary"} sx={{ height: 6, borderRadius: 3 }} />
      <Typography variant="caption" color="text.secondary">{plain.format(n)}% of target</Typography>
    </Stack>
  );
}

export function SectionTitle({ title, help, action }: { title: string; help?: string; action?: ReactNode }) {
  return (
    <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", rowGap: 1 }}>
      <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
        <Typography variant="h3" component="h2">{title}</Typography>
        {help && <Tooltip title={help} arrow><InfoOutlinedIcon fontSize="small" color="action" aria-label={`About ${title}`} tabIndex={0} /></Tooltip>}
      </Stack>
      {action}
    </Stack>
  );
}

/** Small uppercase label used on every stat card (one visual system for Home and dashboard). */
export const Eyebrow = ({ children }: { children: ReactNode }) => (
  <Typography variant="overline" component="p" sx={{ color: "text.secondary", fontWeight: 600, letterSpacing: "0.06em", lineHeight: 1.6 }}>
    {children}
  </Typography>
);

/** One KPI of the day: Actual, Target, Remaining and Progress (when meaningful). */
export function DayKpiCard({ metric, dayLabel = "today" }: { metric: RmDayMetric; dayLabel?: string }) {
  const d = metric.day;
  const name = metricName(metric);
  return (
    <Paper component="section" aria-label={`${name} ${dayLabel}`} sx={{ p: 2.25, display: "flex", flexDirection: "column", gap: 1.25, minWidth: 0 }}>
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "flex-start", gap: 1 }}>
        <Tooltip title={metric.label} arrow placement="top-start"><span><Eyebrow>{name}</Eyebrow></span></Tooltip>
        <StatusChip status={d.status} />
      </Stack>
      <Stack direction="row" spacing={1} sx={{ alignItems: "baseline" }}>
        <Typography component="p" sx={{ fontSize: "2rem", fontWeight: 600, lineHeight: 1.1 }} aria-label={`${name} actual`}>
          {formatValue(d.actual, metric.unit)}
        </Typography>
        {d.target !== null && (
          <Typography color="text.secondary" aria-label={`${name} target`}>of {formatValue(d.target, metric.unit)} target</Typography>
        )}
      </Stack>
      {d.remaining !== null && (
        <Typography variant="body2">
          <strong>{formatValue(d.remaining, metric.unit)}</strong> remaining
        </Typography>
      )}
      <Progress pct={d.progress_pct} label={name} />
      {metric.month_to_date.target_to_date !== null && (
        <Typography variant="caption" color="text.secondary" sx={{ mt: "auto" }}>
          Month to date: {formatValue(metric.month_to_date.actual, metric.unit)} of {formatValue(metric.month_to_date.target_to_date, metric.unit)}
        </Typography>
      )}
    </Paper>
  );
}

/** Groups for the KPI progress table (presentation only). */
export const KPI_GROUPS: { title: string; codes: string[] }[] = [
  { title: "Business", codes: ["RM_R01", "RM_R02", "RM_R03", "RM_R04", "RM_R07", "RM_R14"] },
  { title: "Daily activity", codes: ["RM_R08", "RM_R09", "RM_R10", "RM_R11", "RM_R12"] },
  { title: "Pipeline", codes: ["RM_R05", "RM_R06"] },
  { title: "Client service and CRM discipline", codes: ["RM_R13", "RM_R15", "RM_R16"] },
];

export function StatCard({ label, value, note, tone }: { label: string; value: ReactNode; note?: ReactNode; tone?: ChipColor }) {
  return (
    <Paper sx={{ p: 2.25, minWidth: 0 }} component="section" aria-label={label}>
      <Eyebrow>{label}</Eyebrow>
      <Typography component="p" sx={{ fontSize: "2rem", fontWeight: 600, lineHeight: 1.2, mt: 0.5 }}>{value}</Typography>
      {note && (
        typeof note === "string"
          ? <Chip size="small" label={note} color={tone ?? "default"} variant={tone && tone !== "default" ? "filled" : "outlined"} sx={{ mt: 1, fontWeight: 600 }} />
          : <Box sx={{ mt: 1 }}>{note}</Box>
      )}
    </Paper>
  );
}

export const cardGrid = { display: "grid", gap: 2, gridTemplateColumns: { xs: "1fr", sm: "repeat(2, minmax(0, 1fr))", lg: "repeat(4, minmax(0, 1fr))" } };

export function DaySkeleton({ cards = 4 }: { cards?: number }) {
  return (
    <Box sx={cardGrid} aria-busy="true" aria-label="Loading daily summary">
      {Array.from({ length: cards }, (_, i) => <Skeleton key={i} variant="rounded" height={132} />)}
    </Box>
  );
}

/** Cards shown "at a glance": day-measured counts (calls, meetings, IAPs). */
export const GLANCE_CODES = ["RM_R08", "RM_R11"];
export const glanceMetrics = (s: RmDaySummary) => GLANCE_CODES.map((c) => s.metrics.find((m) => m.code === c)).filter((m): m is RmDayMetric => !!m);

export function planNote(s: RmDaySummary): string | null {
  if (s.plan.state === "ACTIVE") return null;
  const why = s.plan.reason ? ` (${s.plan.reason.replace(/\.$/, "")})` : "";
  return `No active KRA target is configured for you yet${why}, so targets, remaining and progress are not shown. Your activity is still measured.`;
}

export function longDate(iso: string) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(Date.UTC(y, m - 1, d)));
}
