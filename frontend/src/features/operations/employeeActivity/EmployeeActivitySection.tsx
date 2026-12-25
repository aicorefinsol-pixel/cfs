import { Box, Link, Stack, Typography } from "@mui/material";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { BriefcaseBusiness, CalendarCheck, ChevronRight, CircleAlert, Clock, ListChecks, LogIn, PhoneCall, UsersRound } from "lucide-react";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { formatBusinessDate, formatTimeIST } from "../../../components/DateTimeText";
import { activityKey, employeeActivityApi, staffApi, type ActivityFilters, type ActivityOverviewRow, type ActivityTarget, type StaffOverview, type StaffRole, type StaffRow } from "./api";
import { targetNote } from "./progress";
import { Segments } from "./tabs";
import { accent, ActivityTable, ErrorState, focusRing, FollowUpCounts, KpiGrid, KpiSkeleton, PersonAvatar, Pill, TargetCell, type ActivityColumn, type Kpi } from "./ui";

const link = (id: number, date: string) => `/admin/operations/activity/${id}?from=${date}&to=${date}`;

const person = (e: StaffRow["employee"], date: string) => (
  <Stack direction="row" sx={{ alignItems: "center", gap: 1.25, minWidth: 170 }}>
    <PersonAvatar name={e.full_name} />
    <Box sx={{ minWidth: 0 }}>
      <Link component={RouterLink} to={link(e.id, date)} underline="hover" sx={{ color: accent.main, fontWeight: 600, borderRadius: 0.5, ...focusRing }}>{e.full_name}</Link>
      <Typography variant="caption" color="text.secondary" component="div">{e.department.name}</Typography>
    </Box>
  </Stack>
);
const chevron = <Box component="span" aria-hidden sx={{ color: "text.disabled", display: "inline-flex", pt: 0.25 }}><ChevronRight size={17} /></Box>;

function columns(date: string, over: boolean): ActivityColumn<ActivityOverviewRow>[] {
  return [
    { key: "employee", header: "Employee", render: ({ employee: e }) => person(e, date) },
    { key: "calls", header: "Calls", width: 130, render: ({ summary: { calls: c } }) => (
      <TargetCell label="Calls" actual={c.total} target={c.target.value} note={targetNote(c.target)} over={over} sub={`${c.lead} lead · ${c.client} client`} />
    ) },
    { key: "meetings", header: "Meetings", width: 120, render: ({ summary: { meetings: m } }) => (
      <TargetCell label="Meetings" actual={m.completed} target={m.target.value} note={targetNote(m.target)} over={over} />
    ) },
    { key: "tasks", header: "Responsibilities", width: 130, render: ({ summary: { responsibilities: r } }) => (
      <TargetCell label="Responsibilities" actual={r.completed} target={r.expected} note="None scheduled" over={over} />
    ) },
    { key: "followups", header: "Follow-ups", render: ({ summary: { follow_ups: f } }) => (
      <Stack sx={{ alignItems: "flex-start", gap: 0.5 }}>
        <FollowUpCounts due={f.due} completed={f.completed} inferred={f.completed_inferred} />
        {f.overdue_now > 0 && <Pill tone="error" icon={CircleAlert}>{f.overdue_now} overdue now</Pill>}
      </Stack>
    ) },
    { key: "pipeline", header: "Pipeline (now)", align: "right", render: (r) => r.summary.pipeline.open },
    { key: "clients", header: "Clients (now)", align: "right", render: (r) => r.summary.portfolio.clients },
    { key: "reviews", header: "Portfolio reviews", align: "right", render: (r) => r.summary.portfolio.reviews_completed },
    { key: "go", header: "", width: 32, render: () => chevron },
  ];
}

const sum = (rows: ActivityOverviewRow[], pick: (r: ActivityOverviewRow) => number) => rows.reduce((total, r) => total + pick(r), 0);

/** The team's target is shown only when every listed employee has one: a partial sum would mislead. */
function teamTarget(rows: ActivityOverviewRow[], pick: (r: ActivityOverviewRow) => ActivityTarget): Pick<Kpi, "target" | "hint"> {
  const set = rows.map(pick).filter((t) => t.value !== null);
  if (rows.length > 0 && set.length === rows.length) return { target: set.reduce((total, t) => total + (t.value ?? 0), 0) };
  return { target: null, hint: set.length ? `Target set for ${set.length} of ${rows.length} employees` : "No target set" };
}

function kpis(rows: ActivityOverviewRow[], over: boolean): Kpi[] {
  const calls = teamTarget(rows, (r) => r.summary.calls.target);
  const overdue = sum(rows, (r) => r.summary.follow_ups.overdue_now);
  const late = rows.filter((r) => r.summary.follow_ups.overdue_now > 0).length;
  const expected = sum(rows, (r) => r.summary.responsibilities.expected ?? 0);
  return [
    { label: "Calls", icon: PhoneCall, value: sum(rows, (r) => r.summary.calls.total), over, ...calls,
      hint: calls.hint ?? `${sum(rows, (r) => r.summary.calls.lead)} lead · ${sum(rows, (r) => r.summary.calls.client)} existing client` },
    { label: "Meetings", icon: UsersRound, value: sum(rows, (r) => r.summary.meetings.completed), over, ...teamTarget(rows, (r) => r.summary.meetings.target) },
    { label: "Responsibilities", icon: ListChecks, value: sum(rows, (r) => r.summary.responsibilities.completed), over, target: expected || null, hint: expected ? undefined : "None scheduled" },
    { label: "Overdue", now: true, icon: CircleAlert, value: overdue, tone: overdue ? "error" : "success", hint: overdue ? `Follow-ups of ${late} ${late === 1 ? "employee" : "employees"}` : "No overdue follow-ups" },
    { label: "Pipeline", now: true, icon: BriefcaseBusiness, value: sum(rows, (r) => r.summary.pipeline.open), hint: "Open leads and opportunities" },
    { label: "Portfolio reviews", icon: CalendarCheck, value: sum(rows, (r) => r.summary.portfolio.reviews_completed), hint: `${sum(rows, (r) => r.summary.portfolio.clients)} clients assigned now` },
  ];
}

/** The Relationship Managers' own figures: calls, meetings, follow-ups, pipeline and portfolio. */
function RmOverview({ date, filters }: { date: string; filters: ActivityFilters }) {
  const { data, error, isPending, isPlaceholderData, refetch } = useQuery({
    queryKey: activityKey("overview", filters), queryFn: () => employeeActivityApi.overview(filters),
    placeholderData: keepPreviousData, refetchInterval: 60_000,
  });
  const rows = data?.employees ?? [];
  const today = data ? new Date(data.server_time).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }) : date;
  const over = date < today;
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} what="employee activity" />;
  return (
    <>
      {isPending ? <KpiSkeleton count={6} /> : <KpiGrid label="Team activity" items={kpis(rows, over)} />}
      <ActivityTable caption="Employee activity overview" columns={columns(date, over)} rows={rows} getRowId={(r) => r.employee.id}
        loading={isPending} updating={isPlaceholderData} emptyIcon={UsersRound} emptyTitle="No Relationship Managers match" emptyHint="Try another department or employee in the filters above." />
    </>
  );
}

// --- every department ---------------------------------------------------------------------------------

const TEAMS: [StaffRole, string][] = [
  ["RM", "Relationship Managers"], ["HR", "HR"], ["LOAN", "Loan"], ["INSURANCE", "Insurance"], ["MARKETING", "Digital Marketing"], ["OPERATIONS", "Operations"], ["GENERAL", "Other"],
];
const order = (role: StaffRole) => TEAMS.findIndex(([r]) => r === role);
const PAGE = 25;

function staffColumns(date: string, over: boolean): ActivityColumn<StaffRow>[] {
  return [
    { key: "employee", header: "Employee", render: ({ employee: e }) => person(e, date) },
    { key: "login", header: "First login", render: (r) => (r.first_login_at ? formatTimeIST(r.first_login_at) : <Box component="span" sx={{ color: "text.secondary" }}>None</Box>) },
    { key: "duties", header: "Duties", width: 130, render: ({ duties: d }) => <TargetCell label="Duties" actual={d.completed} target={d.expected || null} note="None scheduled" over={over} /> },
    { key: "work", header: "Main work", render: (r) => (r.headline.length === 0 ? <Box component="span" sx={{ color: "text.disabled" }}>—</Box> : (
      <Stack direction="row" component="dl" sx={{ m: 0, columnGap: 2.5, rowGap: 0.75, flexWrap: "wrap" }}>
        {r.headline.map((h) => (
          <Box key={h.label} sx={{ display: "flex", flexDirection: "column-reverse", minWidth: 84 }}>
            <Typography component="dt" variant="caption" color="text.secondary" sx={{ whiteSpace: "nowrap" }}>{h.label}</Typography>
            <Box component="dd" sx={{ m: 0, fontVariantNumeric: "tabular-nums" }}><strong style={{ fontWeight: 600 }}>{h.value}</strong>{h.target !== null && <Box component="span" sx={{ color: "text.secondary" }}> / {h.target}</Box>}</Box>
          </Box>
        ))}
      </Stack>
    )) },
    { key: "pending", header: "Pending (now)", align: "right", render: (r) => r.pending.open },
    { key: "overdue", header: "Overdue (now)", render: (r) => (r.pending.overdue ? <Pill tone="error" icon={CircleAlert}>{r.pending.overdue} overdue</Pill> : <Box component="span" sx={{ color: "text.secondary" }}>None</Box>) },
    { key: "go", header: "", width: 32, render: () => chevron },
  ];
}

function staffKpis(rows: StaffRow[], over: boolean): Kpi[] {
  const add = (pick: (r: StaffRow) => number) => rows.reduce((total, r) => total + pick(r), 0);
  const expected = add((r) => r.duties.expected);
  const overdue = add((r) => r.pending.overdue);
  const late = rows.filter((r) => r.pending.overdue > 0).length;
  return [
    { label: "Employees signed in", icon: LogIn, value: rows.filter((r) => r.first_login_at).length, hint: `Of ${rows.length} active` },
    { label: "Duties completed", icon: ListChecks, value: add((r) => r.duties.completed), over, target: expected || null, hint: expected ? undefined : "None scheduled" },
    { label: "Pending items", now: true, icon: Clock, value: add((r) => r.pending.open), tone: "neutral", hint: "Tasks, follow-ups and open records" },
    { label: "Overdue items", now: true, icon: CircleAlert, value: overdue, tone: overdue ? "error" : "success", hint: overdue ? `For ${late} ${late === 1 ? "employee" : "employees"}` : "Nothing overdue" },
  ];
}

function StaffTable({ data, team, date, isPending, updating }: { data?: StaffOverview; team: StaffRole | "ALL"; date: string; isPending: boolean; updating: boolean }) {
  const [page, setPage] = useState(0);
  const rows = (data?.employees ?? []).filter((r) => team === "ALL" || r.role === team).sort((a, b) => order(a.role) - order(b.role));
  const today = data ? new Date(data.server_time).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }) : date;
  const shown = Math.min(page, Math.max(0, Math.ceil(rows.length / PAGE) - 1));
  return (
    <>
      {isPending ? <KpiSkeleton count={4} /> : <KpiGrid label="Team activity" items={staffKpis(rows, date < today)} />}
      <ActivityTable caption="Employee activity overview" columns={staffColumns(date, date < today)} rows={rows.slice(shown * PAGE, (shown + 1) * PAGE)} getRowId={(r) => r.employee.id} total={rows.length} page={shown}
        onPageChange={setPage} loading={isPending} updating={updating} emptyIcon={UsersRound} emptyTitle="No employees match" emptyHint="Try another department or employee in the filters above." />
    </>
  );
}

/** Every employee's activity for the CFS Monitor's own date and filters. Admin only, information only. */
export function EmployeeActivitySection({ date, department, employee }: { date: string; department: string; employee: string }) {
  const [picked, setPicked] = useState<StaffRole | "ALL">("ALL");
  const filters = { date_from: date, date_to: date, department, employee };
  const { data, error, isPending, isPlaceholderData, refetch } = useQuery({
    queryKey: activityKey("staff-overview", filters), queryFn: () => staffApi.overview(filters),
    placeholderData: keepPreviousData, refetchInterval: 60_000,
  });
  const present = TEAMS.filter(([role]) => data?.employees.some((r) => r.role === role));
  const team = present.some(([role]) => role === picked) ? picked : "ALL";
  const count = (role: StaffRole) => data?.employees.filter((r) => r.role === role).length;
  return (
    <Stack component="section" spacing={2} aria-labelledby="employee-activity-title" sx={{ pt: 1 }}>
      <Box>
        <Typography variant="h3" component="h2" id="employee-activity-title">Employee Activity</Typography>
        <Typography variant="body2" color="text.secondary">Every department on {formatBusinessDate(date)}. Select a name for that employee's duties, work records, pending items and KRA. Figures marked Now are the current position, not that of the chosen date.</Typography>
      </Box>
      {present.length > 1 && (
        <Box sx={{ overflowX: "auto", pb: 0.25 }}>
          <Segments label="Department" value={team} onChange={(v) => setPicked(v as StaffRole | "ALL")} options={[["ALL", `All ${data?.employees.length}`], ...present.map(([role, name]): [string, string] => [role, `${name} ${count(role)}`])]} />
        </Box>
      )}
      {error ? <ErrorState error={error} onRetry={() => void refetch()} what="employee activity" />
        : team === "RM" ? <RmOverview date={date} filters={filters} />
        : <StaffTable key={team} data={data} team={team} date={date} isPending={isPending} updating={isPlaceholderData} />}
    </Stack>
  );
}
