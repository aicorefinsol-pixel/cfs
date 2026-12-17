import { Alert, Box, Card, CardContent, Skeleton, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import type { RmSummary } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { KraPreviewTable } from "./KraPreviewTable";
import { formatValue } from "./rmDaily";
import { RmDailyTracker } from "./RmDailyTracker";
import { PortfolioReviewCompletionCard } from "../portfolioReviewCompletion/PortfolioReviewCompletionCard";
import { RmCompletionOverview } from "../portfolioReviewCompletion/RmCompletionOverview";

/** Item K: the current month in IST (the company's calendar), not the browser's time zone. */
export const istMonth = (d: Date = new Date()) => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d).slice(0, 7);
const NA: Record<string, string> = {
  PERIOD_NOT_STARTED: "period not started (N/A)", CONFIG_INVALID: "configuration error — tell the administrator",
  FIELD_HISTORY_UNAVAILABLE: "client field history not available for this period (N/A)",
  NO_MEETINGS: "no meetings", NO_OPEN_OPPORTUNITIES: "no open opportunities (N/A)", NO_DIGITAL_LEAD_DAYS_DUE: "no digital lead-days due (N/A)",
  NO_ASSIGNMENTS: "no leads assigned (N/A)", NO_REVIEWS_DUE: "no reviews due (N/A)", NO_ACTIVITIES: "no activities (N/A)", NO_CLIENTS: "no clients (N/A)",
};

function MonthPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return <TextField type="month" size="small" label="Month" value={value} onChange={(e) => onChange(e.target.value)}
    slotProps={{ inputLabel: { shrink: true }, htmlInput: { max: istMonth() } }} sx={{ maxWidth: 200 }} />;
}

/** Item K: a month that has not started answers 200 with period_state FUTURE and no metrics. */
function FutureMonth() {
  return <Alert severity="info">This month has not started yet, so there is nothing to measure. Choose the current or an earlier month.</Alert>;
}
/** N1: business-transaction states in plain words; a SUBMITTED transaction is not verified yet
 * and never counts (D-26). Display only: the API values are unchanged. */
export const TXN_STATUS_LABEL: Record<string, string> = {
  SUBMITTED: "Not verified", VERIFIED: "Verified", REJECTED: "Rejected", REVERSED: "Reversed",
};
const UNIT_LABEL: Record<string, string> = { INR: "₹", PERCENT: "%", COUNT: "count" };
const isFuture = (s?: RmSummary | RmSummary[]) => (Array.isArray(s) ? s.some((x) => x.period_state === "FUTURE") : s?.period_state === "FUTURE");
const split = (m: string) => ({ year: Number(m.slice(0, 4)), month: Number(m.slice(5, 7)) });

function SummaryTable({ summary }: { summary: RmSummary }) {
  return (
    <Card variant="outlined" component="section" aria-label={`${summary.employee_name} KPIs`}><CardContent>
      <Typography variant="subtitle1">{summary.employee_name}{summary.period_state === "CURRENT" ? " · month in progress (provisional)" : ""}</Typography>
      <Typography variant="caption" color="text.secondary">
        Transactions: {Object.entries(summary.transactions).map(([k, v]) => `${(TXN_STATUS_LABEL[k] ?? k).toLowerCase()} ${v}`).join(" · ")} · open opportunities {summary.open_opportunities}
      </Typography>
      {summary.kra ? <KraPreviewTable preview={summary.kra} name={summary.employee_name} naLabels={NA} /> : (
      <Table size="small" aria-label={`${summary.employee_name} measured actuals`}>
        <TableHead><TableRow><TableCell>KPI</TableCell><TableCell>Measured actual</TableCell><TableCell>Unit</TableCell></TableRow></TableHead>
        <TableBody>{summary.metrics.map((m) => (
          <TableRow key={m.code}><TableCell>{m.label}</TableCell>
            <TableCell>{m.actual === null || m.actual === undefined ? (NA[m.na_reason] ?? m.na_reason) : formatValue(m.actual, m.unit)}</TableCell>
            <TableCell>{UNIT_LABEL[m.unit] ?? m.unit}</TableCell></TableRow>
        ))}</TableBody>
      </Table>)}
    </CardContent></Card>
  );
}

function SummarySkeleton() {
  return <Skeleton variant="rounded" height={160} aria-label="Loading month summary" />;
}

/** N1: live measurement, not the official KRA record (that is "My performance" on Home). */
const LIVE_NOTE = "Live figures, measured each time you open this page. Your official KRA score is the stored monthly record under \u201cMy performance\u201d on Home.";

/** The RM's own dashboard: the daily KPI tracker (24 Oct 2026), then the month's measured
 * actuals - the same figures the KRA engine will use (not a score), unchanged. */
export function MyRmDashboardPage() {
  const [month, setMonth] = useState(istMonth);
  const { year, month: m } = split(month);
  const q = useQuery({ queryKey: ["rm-dashboard", year, m], queryFn: () => crmApi.myDashboard(year, m) });
  return (
    <Stack spacing={4}>
      <Box><Typography variant="h2" component="h1">My dashboard</Typography>
        <Typography color="text.secondary">Your day against your targets, and the month's measured actuals.</Typography></Box>
      <RmDailyTracker />
      <PortfolioReviewCompletionCard />
      <Stack spacing={2} component="section" aria-label="Month summary">
        <Box><Typography variant="h3" component="h2">Month summary</Typography>
          <Typography variant="body2" color="text.secondary">{q.data?.note ?? "Measured actuals for the month."}</Typography>
          <Typography variant="caption" color="text.secondary">{LIVE_NOTE}</Typography></Box>
        <MonthPicker value={month} onChange={setMonth} />
        {q.isPending && <SummarySkeleton />}
        {q.isError && (q.error instanceof ApiError && q.error.status === 404
          ? <Alert severity="info">Your login is not linked to an employee record, so the month summary is not available.</Alert>
          : <ApiErrorAlert error={q.error} />)}
        {q.data && (isFuture(q.data) ? <FutureMonth /> : <SummaryTable summary={q.data} />)}
      </Stack>
    </Stack>
  );
}

/** Boss / Admin: every active RM's measured actuals for a month. */
export function RmOverviewPage() {
  const [month, setMonth] = useState(istMonth);
  const { year, month: m } = split(month);
  const q = useQuery({ queryKey: ["rm-overview", year, m], queryFn: () => crmApi.rmOverview(year, m) });
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">RM dashboards</Typography>
      <Typography variant="caption" color="text.secondary">Live figures, measured each time this page is opened; not the stored KRA scores.</Typography>
      <RmCompletionOverview />
      <MonthPicker value={month} onChange={setMonth} />
      {q.isPending && <SummarySkeleton />}
      {q.isError && <ApiErrorAlert error={q.error} />}
      {q.data && isFuture(q.data) && <FutureMonth />}
      {q.data && q.data.length === 0 && <Alert severity="info">No active Relationship Managers.</Alert>}
      {!isFuture(q.data) && (q.data ?? []).map((s) => <SummaryTable key={s.employee} summary={s} />)}
    </Stack>
  );
}
