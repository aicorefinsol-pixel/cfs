/** My dashboard: the RM daily KPI tracker (24 Oct 2026). A date (today in IST by default), the
 * day at a glance, the day's recorded work, and every R01-R16 KPI with the selected day, month to
 * date, target to date, monthly target, remaining and progress - all as the backend reports them
 * (targets from the active KRA plan or an HR-set employee target, company calendar). */
import { Alert, Box, Button, Chip, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Tooltip, Typography } from "@mui/material";
import { Fragment, useState } from "react";

import type { RmDayMetric, RmDaySummary } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { FollowUpsCard } from "./RmDailySummary";
import {
  DayKpiCard, DaySkeleton, Eyebrow, KPI_GROUPS, Progress, SectionTitle, StatCard, StatusChip, cardGrid, formatValue,
  glanceMetrics, istToday, longDate, metricName, planNote, useRmDay,
} from "./rmDaily";

export function RmDailyTracker() {
  const today = istToday();
  const [date, setDate] = useState(today);
  const q = useRmDay(date);
  const s = q.data;
  const isToday = date === today;
  return (
    <Stack spacing={2.5} component="section" aria-label="Daily tracker">
      <Paper sx={{ p: { xs: 2, sm: 2.5 } }}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}>
          <Box>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 0.5 }}>
              <Chip size="small" color={isToday ? "primary" : "default"} variant={isToday ? "filled" : "outlined"} label={isToday ? "Today" : "Selected date"} />
              {s && s.period_state !== "FUTURE" && (
                <Chip size="small" variant="outlined" label={s.is_working_day ? "Working day" : "Not a working day"} />
              )}
            </Stack>
            <Typography variant="h3" component="h2">{longDate(date)}</Typography>
            <Typography variant="body2" color="text.secondary">Business date in India Standard Time (IST)</Typography>
          </Box>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <TextField type="date" label="Date" value={date} onChange={(e) => e.target.value && setDate(e.target.value)}
              slotProps={{ inputLabel: { shrink: true }, htmlInput: { max: today } }} sx={{ width: 180 }} />
            {!isToday && <Button onClick={() => setDate(today)}>Back to today</Button>}
          </Stack>
        </Stack>
      </Paper>

      {q.isLoading && <DaySkeleton />}
      {q.isError && <ApiErrorAlert error={q.error} />}
      {s === null && <Alert severity="info">Your login is not linked to an employee record, so the daily tracker is not available.</Alert>}
      {s && <TrackerBody summary={s} isToday={isToday} />}
    </Stack>
  );
}

function TrackerBody({ summary: s, isToday }: { summary: RmDaySummary; isToday: boolean }) {
  if (s.period_state === "FUTURE") {
    return <Alert severity="info">This date is in the future, so nothing has been recorded yet. Choose today or an earlier date.</Alert>;
  }
  const dayLabel = isToday ? "today" : "on this day";
  return (
    <Stack spacing={3}>
      <Stack spacing={1}>
        {planNote(s) && <Alert severity="info" variant="outlined">{planNote(s)}</Alert>}
        {!s.employed_on_date && <Alert severity="info" variant="outlined">You were not employed on this date, so there is no daily target.</Alert>}
        {s.employed_on_date && !s.is_working_day && (
          <Alert severity="info" variant="outlined">This is a holiday or weekly off on the company calendar, so there is no daily target. Anything you logged still counts towards the month.</Alert>
        )}
      </Stack>

      <Stack spacing={1.5}>
        <SectionTitle title={isToday ? "Today at a glance" : "Day at a glance"}
          help="Daily targets appear only for KPIs whose active KRA target is set per working day." />
        <Box sx={cardGrid}>
          {glanceMetrics(s).map((m) => <DayKpiCard key={m.code} metric={m} dayLabel={dayLabel} />)}
          <FollowUpsCard summary={s} dayLabel={dayLabel} />
          <StatCard label="Business verified" value={s.activity?.transactions.VERIFIED ?? 0}
            note={`${s.activity?.transactions.SUBMITTED ?? 0} awaiting verification`} />
        </Box>
      </Stack>

      {s.activity && <DailyWork activity={s.activity} dayLabel={dayLabel} />}

      <Stack spacing={1.5}>
        <SectionTitle title="KPI progress"
          help="Selected day and month to date for every KPI. Remaining and progress are shown only where they are meaningful: higher-is-better counts and amounts with an active target. Per-working-day targets accumulate over the company's working days up to and including the selected date." />
        <Typography variant="body2" color="text.secondary">
          Month to date runs from 1 {new Intl.DateTimeFormat("en-IN", { month: "long", timeZone: "UTC" }).format(new Date(Date.UTC(s.month.year, s.month.month - 1, 1)))} to the selected date
          · {s.month.eligible_working_days_to_date} of {s.month.eligible_working_days} working days so far
        </Typography>
        <KpiProgressTable metrics={s.metrics} />
      </Stack>
    </Stack>
  );
}

function DailyWork({ activity, dayLabel }: { activity: NonNullable<RmDaySummary["activity"]>; dayLabel: string }) {
  const calls = activity.lead_calls;
  const acts = activity.client_activities;
  const empty = calls.total === 0 && acts.total === 0;
  return (
    <Stack spacing={1.5}>
      <SectionTitle title="Daily work" help="Lead calls count by the time they were logged; client activities by when they happened (IST). Calls marked as duplicates are excluded. Call duration is not recorded, so no duration rule is applied." />
      {empty ? (
        <Paper sx={{ p: 3, textAlign: "center" }}>
          <Typography color="text.secondary">No lead calls or client activities were recorded {dayLabel}.</Typography>
        </Paper>
      ) : (
        <Box sx={{ display: "grid", gap: 2, gridTemplateColumns: { xs: "1fr", md: "repeat(2, minmax(0, 1fr))" } }}>
          <Paper component="section" aria-label="Lead calls" sx={{ p: 2.25 }}>
            <Eyebrow>Lead calls</Eyebrow>
            <Stack direction="row" spacing={3} sx={{ my: 1, flexWrap: "wrap" }}>
              <Figure value={calls.total} label="logged" />
              <Figure value={calls.distinct_leads} label="leads" />
              <Figure value={calls.connected} label="connected" />
            </Stack>
            <Breakdown rows={calls.by_outcome} />
          </Paper>
          <Paper component="section" aria-label="Client activities" sx={{ p: 2.25 }}>
            <Eyebrow>Client activities</Eyebrow>
            <Stack direction="row" spacing={3} sx={{ my: 1, flexWrap: "wrap" }}>
              <Figure value={acts.total} label="logged" />
              <Figure value={acts.calls} label="calls" />
              <Tooltip arrow title="In-person or video meetings, at most one per client per day (R11).">
                <span><Figure value={acts.qualifying_meetings} label="qualifying meetings" /></span>
              </Tooltip>
            </Stack>
            <Breakdown rows={acts.by_kind} />
          </Paper>
        </Box>
      )}
    </Stack>
  );
}

const Figure = ({ value, label }: { value: number; label: string }) => (
  <Box><Typography component="span" sx={{ fontSize: "1.5rem", fontWeight: 600 }}>{value}</Typography>
    <Typography component="span" variant="body2" color="text.secondary"> {label}</Typography></Box>
);

const Breakdown = ({ rows }: { rows: { label: string; count: number }[] }) =>
  rows.length === 0 ? null : (
    <Stack direction="row" sx={{ flexWrap: "wrap", gap: 0.75 }}>
      {rows.map((r) => <Chip key={r.label} size="small" variant="outlined" label={`${r.label}: ${r.count}`} />)}
    </Stack>
  );

const HEAD_HELP: Record<string, string> = {
  "Selected day": "The selected day's actual and, where the KPI's target is set per working day, that day's target.",
  "Month to date": "From the 1st of the month up to and including the selected day.",
  "Target to date": "Per-working-day targets added up over the company's working days so far (joining and leaving dates respected).",
  "Monthly target": "The whole month's target: per month, or per working day x the month's eligible working days.",
  Remaining: "Still to achieve against the target to date (or the monthly target when it is set per month). Only for higher-is-better counts and amounts.",
};

function Head({ label, width }: { label: string; width?: number }) {
  const help = HEAD_HELP[label];
  return (
    <TableCell sx={width ? { width } : undefined}>
      {help ? <Tooltip arrow title={help}><span tabIndex={0} style={{ borderBottom: "1px dotted currentColor" }}>{label}</span></Tooltip> : label}
    </TableCell>
  );
}

function KpiProgressTable({ metrics }: { metrics: RmDayMetric[] }) {
  const byCode = new Map(metrics.map((m) => [m.code, m]));
  const grouped = KPI_GROUPS.map((g) => ({ ...g, rows: g.codes.map((c) => byCode.get(c)).filter((m): m is RmDayMetric => !!m) }));
  const known = new Set(KPI_GROUPS.flatMap((g) => g.codes));
  const other = metrics.filter((m) => !known.has(m.code));
  if (other.length) grouped.push({ title: "Other", codes: [], rows: other });
  return (
    <TableContainer component={Paper}>
      <Table size="small" aria-label="KPI progress" sx={{ minWidth: 920 }}>
        <TableHead>
          <TableRow>
            <Head label="KPI" />
            <Head label="Selected day" />
            <Head label="Month to date" />
            <Head label="Target to date" />
            <Head label="Monthly target" />
            <Head label="Remaining" />
            <Head label="Progress" width={150} />
            <Head label="Status" />
          </TableRow>
        </TableHead>
        <TableBody>
          {grouped.filter((g) => g.rows.length).map((g) => (
            <Fragment key={g.title}>
              <TableRow>
                <TableCell colSpan={8} sx={{ bgcolor: "background.default", py: 0.75 }}>
                  <Eyebrow>{g.title}</Eyebrow>
                </TableCell>
              </TableRow>
              {g.rows.map((m) => <KpiRow key={m.code} m={m} />)}
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function KpiRow({ m }: { m: RmDayMetric }) {
  const mtd = m.month_to_date;
  const name = metricName(m);
  return (
    <TableRow hover>
      <TableCell>
        <Tooltip arrow title={m.label}><Typography variant="body2" sx={{ fontWeight: 600 }}>{name}</Typography></Tooltip>
        <Typography variant="caption" color="text.secondary">
          {m.target.basis === "PER_WORKING_DAY" ? "Target per working day" : m.target.basis === "PER_MONTH" ? "Target per month" : "No active target"}
          {m.target.source === "OVERRIDE" ? " · your own target" : ""}{m.direction === "LOWER" ? " · lower is better" : ""}
        </Typography>
      </TableCell>
      <TableCell>
        {m.day.measurable ? (
          <Stack spacing={0.5} sx={{ alignItems: "flex-start" }}>
            <span>{formatValue(m.day.actual, m.unit)}{m.day.target !== null && <Typography component="span" variant="caption" color="text.secondary"> of {formatValue(m.day.target, m.unit)}</Typography>}</span>
            {m.day.status !== "MONTHLY_TARGET_ONLY" && <StatusChip status={m.day.status} />}
          </Stack>
        ) : (
          <Tooltip arrow title={m.day.reason}><Typography variant="body2" color="text.secondary" tabIndex={0}>Month only</Typography></Tooltip>
        )}
      </TableCell>
      <TableCell>
        {formatValue(mtd.actual, m.unit)}
        {mtd.pending ? <Typography variant="caption" color="text.secondary" component="div">{mtd.pending} still in their window</Typography> : null}
      </TableCell>
      <TableCell>{formatValue(mtd.target_to_date, m.unit)}</TableCell>
      <TableCell>{formatValue(mtd.monthly_target, m.unit)}</TableCell>
      <TableCell>{formatValue(mtd.remaining, m.unit)}</TableCell>
      <TableCell><Progress pct={mtd.progress_pct} label={name} /></TableCell>
      <TableCell><StatusChip status={mtd.status} help={mtd.na_reason ? `Not applicable: ${mtd.na_reason.split("_").join(" ").toLowerCase()}.` : undefined} /></TableCell>
    </TableRow>
  );
}
