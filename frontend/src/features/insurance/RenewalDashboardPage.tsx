/** Insurance renewals dashboard (3 Nov 2026): one renewal case per policy term, opened by the
 * server 30 days before expiry and assigned to the policy's responsible employee. Every number
 * here comes from the server (dashboard and KPI endpoints); nothing is calculated in the browser.
 * Staff see every case (default "My renewals"); only the assignee or an Insurance Manager can
 * change a case. Employee-wise reports are for Insurance Managers; staff see their own row.
 * Renewal follow-ups are separate from the Prospect follow-up feature (approved decision). */
import {
  Alert, Box, Button, Chip, MenuItem, Paper, Stack, Tab, Table, TableBody, TableCell, TableContainer,
  TableHead, TableRow, Tabs, TextField, ToggleButton, ToggleButtonGroup, Typography,
} from "@mui/material";
import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import { SummaryTiles } from "../../components/SummaryTiles";
import { formatAmount, formatDate, isIsoDate, isMonth } from "./clientPolicyLabels";
import { useInsuranceCompanies } from "./clientPolicyQueries";
import { useInsuranceOptions } from "./queries";
import {
  CASE_STATUS_LABEL, CLIENT_RESPONSE_LABEL, type CaseStatusFilter, type RenewalCase, type RenewalCaseFilters,
  type RenewalCaseStatus, type RenewalKpiRow, type RenewalScope,
} from "./renewalApi";
import { useRenewalAssignees, useRenewalCases, useRenewalDashboard, useRenewalKpis } from "./renewalQueries";

export function CaseStatusChip({ status, overdue }: { status: RenewalCaseStatus; overdue?: boolean }) {
  const closedBad = status === "DECLINED" || status === "LOST";
  const color = status === "RENEWED" ? "success" : closedBad ? "error" : status === "NOT_APPLICABLE" || status === "CANCELLED" ? "default" : "warning";
  return (
    <Stack direction="row" spacing={0.5} component="span" sx={{ display: "inline-flex" }}>
      <Chip size="small" color={color} variant={status === "RENEWED" || closedBad ? "filled" : "outlined"} label={CASE_STATUS_LABEL[status]} />
      {overdue && <Chip size="small" color="error" label="Overdue" />}
    </Stack>
  );
}

function daysText(days: number): string {
  if (days > 1) return `in ${days} days`;
  if (days === 1) return "tomorrow";
  if (days === 0) return "today";
  return `${-days} day${days === -1 ? "" : "s"} ago`;
}

export const rate = (value: number | null) => (value === null ? "—" : `${value.toFixed(1)}%`);

const STATUS_FILTERS: { value: CaseStatusFilter | ""; label: string }[] = [
  { value: "open", label: "Open (all)" },
  { value: "", label: "All statuses" },
  { value: "overdue", label: "Overdue" },
  ...(["PENDING", "CONTACTED", "QUOTATION_SENT", "AWAITING_CLIENT", "RENEWED", "DECLINED", "LOST", "NOT_APPLICABLE", "CANCELLED"] as RenewalCaseStatus[])
    .map((s) => ({ value: s as CaseStatusFilter, label: CASE_STATUS_LABEL[s] })),
  { value: "closed", label: "Closed (all)" },
];

function KpiTable({ rows, caption }: { rows: { name: string; row: RenewalKpiRow }[]; caption: string }) {
  const heads = ["Employee", "Eligible", "Renewed", "Declined", "Lost", "Open", "Overdue", "Conversion", "On time", "Follow-ups done", "Premium retention"];
  return (
    <TableContainer component={Paper}>
      <Table size="small" aria-label={caption}>
        <TableHead><TableRow>{heads.map((h) => <TableCell key={h}>{h}</TableCell>)}</TableRow></TableHead>
        <TableBody>
          {rows.map(({ name, row }) => (
            <TableRow key={name}>
              <TableCell>{name}</TableCell>
              <TableCell>{row.eligible}</TableCell>
              <TableCell>{row.renewed}</TableCell>
              <TableCell>{row.declined}</TableCell>
              <TableCell>{row.lost}</TableCell>
              <TableCell>{row.open}</TableCell>
              <TableCell>{row.overdue}</TableCell>
              <TableCell>{rate(row.conversion_rate)}</TableCell>
              <TableCell>{rate(row.on_time_rate)}</TableCell>
              <TableCell>{rate(row.follow_up_completion_rate)} ({row.follow_ups_completed}/{row.follow_ups_due})</TableCell>
              <TableCell>{rate(row.premium_retention_rate)}</TableCell>
            </TableRow>
          ))}
          {rows.length === 0 && <TableRow><TableCell colSpan={heads.length}>No renewal cases due in this month.</TableCell></TableRow>}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function EmployeeReport({ filters }: { filters: { insurer?: number; insurance_type?: number } }) {
  const [cohortInput, setCohortInput] = useState("");
  const cohort = isMonth(cohortInput) ? cohortInput : undefined;
  const kpis = useRenewalKpis({ cohort, ...filters });
  const k = kpis.data;
  const rows = (k?.employees ?? []).map((r) => ({ name: r.employee_name ?? "Unassigned", row: r }));
  return (
    <Stack spacing={2} sx={{ mt: 2 }}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: { sm: "center" } }}>
        <TextField size="small" type="month" label="Cohort (due month)" value={cohortInput || k?.cohort || ""}
          slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => setCohortInput(e.target.value)}
          error={!!cohortInput && !isMonth(cohortInput)} helperText={cohortInput && !isMonth(cohortInput) ? "Use the format YYYY-MM." : " "} />
        {k && <Chip color={k.status === "final" ? "success" : "warning"} label={k.status === "final" ? "Final" : "Provisional"} />}
      </Stack>
      {kpis.isError && <ApiErrorAlert error={kpis.error} />}
      {k && k.status === "provisional" && (
        <Alert severity="info">Provisional: {k.provisional_reasons.join(" ")}</Alert>
      )}
      {k?.premium_frequency_mixed && (
        <Alert severity="warning">Premiums in this cohort have different payment frequencies; premium retention compares the amounts as recorded.</Alert>
      )}
      <SummaryTiles label="Renewal KPIs" tiles={[
        { label: "Eligible", value: k?.total.eligible, hint: "Due this month, excluding cancelled and not applicable" },
        { label: "Renewed", value: k?.total.renewed },
        { label: "Declined", value: k?.total.declined },
        { label: "Lost", value: k?.total.lost },
        { label: "Open", value: k?.total.open, attention: true },
      ]} />
      {k && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="body2">
            Conversion {rate(k.total.conversion_rate)} · On time {rate(k.total.on_time_rate)} ·
            Follow-up completion {rate(k.total.follow_up_completion_rate)} · Premium retention {rate(k.total.premium_retention_rate)}
            {" "}({formatAmount(k.total.premium_renewed)} of {formatAmount(k.total.premium_due)} expiring premium)
          </Typography>
          <Typography variant="caption" color="text.secondary">
            Cohort = month of the expiry date: a renewal done later still counts in its due month. {k.excluded} excluded (cancelled or not applicable).
            A case counts for the employee who owned it at the outcome (open cases: the current assignee).
          </Typography>
        </Paper>
      )}
      {kpis.isLoading ? <Typography>Loading the report…</Typography> : k && (
        <KpiTable caption={k.is_manager ? "Employee renewal report" : "My renewal report"} rows={rows} />
      )}
    </Stack>
  );
}

export function RenewalDashboardPage() {
  const navigate = useNavigate();
  const [scope, setScope] = useState<RenewalScope>("mine");
  const [employee, setEmployee] = useState("");
  const [insurer, setInsurer] = useState("");
  const [type, setType] = useState("");
  const [status, setStatus] = useState<CaseStatusFilter | "">("open");
  const [dueFrom, setDueFrom] = useState("");
  const [dueTo, setDueTo] = useState("");
  const [cohort, setCohort] = useState("");
  const [q, setQ] = useState("");
  const [tab, setTab] = useState<"cases" | "report">("cases");
  const [page, setPage] = useState(0);
  const companies = useInsuranceCompanies();
  const options = useInsuranceOptions();

  const dims = {
    scope, employee: employee || undefined,
    insurer: insurer ? Number(insurer) : undefined,
    insurance_type: type ? Number(type) : undefined,
  };
  const dashboard = useRenewalDashboard(dims);
  const d = dashboard.data;
  const manager = d?.is_manager === true;
  const assignees = useRenewalAssignees(manager);
  const filters: RenewalCaseFilters = {
    ...dims, status: status || undefined, page: page + 1,
    due_from: isIsoDate(dueFrom) ? dueFrom : undefined, due_to: isIsoDate(dueTo) ? dueTo : undefined,
    cohort: isMonth(cohort) ? cohort : undefined, q: q.trim() || undefined,
  };
  const cases = useRenewalCases(filters);
  const reset = (fn: () => void) => { fn(); setPage(0); };

  const columns: Column<RenewalCase>[] = [
    { key: "client", header: "Client", render: (c) => <strong>{c.policy.client_name}</strong> },
    { key: "number", header: "Policy number", render: (c) => c.term.policy_number },
    { key: "insurer", header: "Insurer", render: (c) => c.policy.company_name },
    { key: "type", header: "Type", render: (c) => c.policy.insurance_type_display },
    { key: "expiry", header: "Expiry", render: (c) => `${formatDate(c.due_date)} · ${daysText(c.days_to_expiry)}` },
    { key: "status", header: "Status", render: (c) => <CaseStatusChip status={c.status} overdue={c.is_overdue} /> },
    { key: "owner", header: "Assigned to", render: (c) => c.assigned_to?.full_name ?? <Chip size="small" color="warning" label="Unassigned" /> },
    { key: "response", header: "Client response", render: (c) => (c.client_response ? CLIENT_RESPONSE_LABEL[c.client_response] : "—") },
    { key: "next", header: "Next follow-up", render: (c) => formatDate(c.next_follow_up_on) },
    { key: "open", header: "", render: (c) => (
      <Button size="small" onClick={() => navigate(`/insurance/renewals/cases/${c.id}`)} aria-label={`Open renewal case ${c.term.policy_number}`}>Open</Button>
    ) },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow={d ? `Insurance · as of ${formatDate(d.as_of)} (IST)` : "Insurance"} title="Insurance renewals"
        subtitle="Renewal cases open 30 days before expiry and go to the policy's responsible employee. Reminders go out 60, 30, 15, 7, 1 and 0 days before expiry."
        actions={<Button component={RouterLink} to="/insurance/renewals/outcomes">Policy renewal outcomes</Button>} />
      <ToggleButtonGroup exclusive size="small" value={scope} aria-label="Whose renewals"
        onChange={(_, next: RenewalScope | null) => next && reset(() => setScope(next))}>
        <ToggleButton value="mine">My renewals</ToggleButton>
        <ToggleButton value="all">All renewals</ToggleButton>
      </ToggleButtonGroup>
      {dashboard.isError && <ApiErrorAlert error={dashboard.error} />}
      <SummaryTiles label="Renewal workload" tiles={[
        { label: "Upcoming renewals", value: d?.cards.upcoming_renewals, hint: "31–60 days; case not opened yet" },
        { label: "My renewals", value: d?.cards.my_renewals, hint: "Open cases assigned to me" },
        { label: "Follow-ups due today", value: d?.cards.follow_ups_due_today, hint: d ? `${d.cards.follow_ups_missed} missed` : undefined, attention: true },
        { label: "Overdue renewals", value: d?.cards.overdue_renewals, hint: "Open and past expiry", attention: true },
        { label: "Renewed this month", value: d?.cards.renewed_this_month, hint: "By completion date" },
        { label: "Declined / lost this month", value: d?.cards.declined_lost_this_month },
      ]} />
      <SummaryTiles label="Renewal pipeline" tiles={[
        { label: "Overdue", value: d?.pipeline.overdue, attention: true },
        { label: "0–30 days", value: d?.pipeline.days_0_30 },
        { label: "31–60 days", value: d?.pipeline.days_31_60 },
        { label: "61–90 days", value: d?.pipeline.days_61_90 },
      ]} />
      {d && d.cards.unassigned_cases > 0 && (
        <Alert severity="warning">{d.cards.unassigned_cases} open case(s) have no eligible responsible employee{manager ? " — assign them from the case page." : "; an Insurance Manager will assign them."}</Alert>
      )}
      <Paper sx={{ p: 2 }}>
        <Stack direction="row" spacing={1.5} useFlexGap sx={{ flexWrap: "wrap" }}>
          {manager && (
            <TextField select size="small" label="Employee" value={employee} sx={{ minWidth: 180 }} onChange={(e) => reset(() => setEmployee(e.target.value))}>
              <MenuItem value="">Everyone</MenuItem>
              <MenuItem value="none">Unassigned</MenuItem>
              {(assignees.data ?? []).map((a) => <MenuItem key={a.id} value={String(a.id)}>{a.full_name}</MenuItem>)}
            </TextField>
          )}
          <TextField select size="small" label="Insurer" value={insurer} sx={{ minWidth: 160 }} onChange={(e) => reset(() => setInsurer(e.target.value))}>
            <MenuItem value="">All insurers</MenuItem>
            {(companies.data ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Insurance type" value={type} sx={{ minWidth: 160 }} onChange={(e) => reset(() => setType(e.target.value))}>
            <MenuItem value="">All types</MenuItem>
            {(options.data?.insurance_types ?? []).map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.label}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Status" value={status} sx={{ minWidth: 160 }} onChange={(e) => reset(() => setStatus(e.target.value as CaseStatusFilter | ""))}>
            {STATUS_FILTERS.map((s) => <MenuItem key={s.value || "all"} value={s.value}>{s.label}</MenuItem>)}
          </TextField>
          <TextField size="small" type="date" label="Expiry from" value={dueFrom} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => reset(() => setDueFrom(e.target.value))} />
          <TextField size="small" type="date" label="Expiry to" value={dueTo} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => reset(() => setDueTo(e.target.value))} />
          <TextField size="small" type="month" label="Cohort month" value={cohort} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => reset(() => setCohort(e.target.value))} />
          <TextField size="small" label="Search" placeholder="Client or policy number" value={q} onChange={(e) => reset(() => setQ(e.target.value))} />
        </Stack>
      </Paper>
      <Box>
        <Tabs value={tab} onChange={(_, next: "cases" | "report") => setTab(next)} aria-label="Renewal views">
          <Tab value="cases" label={`Renewal cases${cases.data ? ` (${cases.data.count})` : ""}`} />
          <Tab value="report" label={manager ? "Employee report" : "My report"} />
        </Tabs>
        {tab === "cases" && (
          <>
            {cases.isError && <ApiErrorAlert error={cases.error} />}
            <Box sx={{ overflowX: "auto", mt: 1 }}>
              <DataTable caption="Renewal cases" columns={columns} rows={cases.data?.results ?? []} getRowId={(c) => c.id}
                loading={cases.isLoading || cases.isFetching} total={cases.data?.count ?? 0} page={page} onPageChange={setPage}
                emptyMessage={scope === "mine" ? "No renewal cases assigned to you match these filters." : "No renewal cases match these filters."} />
            </Box>
          </>
        )}
        {tab === "report" && <EmployeeReport filters={{ insurer: dims.insurer, insurance_type: dims.insurance_type }} />}
      </Box>
    </Stack>
  );
}
