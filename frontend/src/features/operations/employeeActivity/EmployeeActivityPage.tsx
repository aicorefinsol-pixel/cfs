import { Box, Breadcrumbs, Button, Link, ListSubheader, MenuItem, Paper, Skeleton, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Activity, BriefcaseBusiness, Building2, CalendarClock, CalendarDays, ClipboardCheck, Download, LayoutDashboard, PhoneCall, UsersRound, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Link as RouterLink, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { ApiErrorAlert } from "../../../components/ApiErrorAlert";
import { formatBusinessDate, formatTimeIST } from "../../../components/DateTimeText";
import { shiftDate } from "../shiftDate";
import { activityKey, downloadEmployeeActivity, employeeActivityApi, staffApi, type EmployeeActivityDetail, type FollowUpScope, type StaffDetail } from "./api";
import { KraTab, RecordTab, StaffSummaryTab, TAB_ICON } from "./staff";
import { CallsTab, FollowUpsTab, MeetingsTab, PipelineTab, PortfolioTab, Segments, SummaryTab } from "./tabs";
import { accent, ActivityTable, card, ErrorState, focusRing, KpiSkeleton, PersonAvatar } from "./ui";

/** The Relationship Manager's own tabs, unchanged. */
const RM_TABS: [name: string, icon: LucideIcon][] = [
  ["Calls", PhoneCall], ["Meetings", UsersRound], ["Follow-ups", CalendarClock], ["Pipeline", BriefcaseBusiness], ["Portfolio", ClipboardCheck],
];
const SHORTCUTS: Record<string, [number, number]> = { today: [0, 0], yesterday: [-1, -1], week: [-6, 0] };
const MONITOR = "/admin/operations";
const dateField = { width: { xs: "calc(50% - 6px)", sm: 146, lg: 160 } };

/** One employee's working activity between two business dates. Admin only, information only: there
 * is nothing to approve, review or change here. Every department shares this page; the role decides
 * the tabs. The dates live in the address, so they stay the same between tabs, employees, a reload
 * and the Back button. */
export function EmployeeActivityPage() {
  const id = Number(useParams().id);
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  const [picked, setTab] = useState("Summary");
  const [party, setParty] = useState("");
  const [status, setStatus] = useState("");
  const [scope, setScope] = useState<FollowUpScope>("DUE_IN_RANGE");
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<unknown>(null);

  const range = { date_from: search.get("from") ?? undefined, date_to: search.get("to") ?? undefined };
  const { data, error: staffError, isPending: staffPending, isPlaceholderData: staffUpdating, refetch: refetchStaff } = useQuery({
    queryKey: activityKey("staff-detail", id, range), queryFn: () => staffApi.detail(id, range),
    // keep the figures while the dates change, but never show one employee's figures for another
    placeholderData: (previous: StaffDetail | undefined) => (previous?.employee.id === id ? previous : undefined),
  });
  const isRm = data?.role === "RM";
  const rm = useQuery({
    queryKey: activityKey("detail", id, range), queryFn: () => employeeActivityApi.detail(id, range), enabled: isRm,
    placeholderData: (previous: EmployeeActivityDetail | undefined) => (previous?.employee.id === id ? previous : undefined),
  });
  const error = staffError ?? (isRm ? rm.error : null);
  const isPending = staffPending || (isRm && rm.isPending);
  const updating = staffUpdating || (isRm && rm.isPlaceholderData);
  const refetch = () => Promise.all([refetchStaff(), ...(isRm ? [rm.refetch()] : [])]);
  const { data: overview } = useQuery({ queryKey: activityKey("staff-overview", {}), queryFn: () => staffApi.overview({}), staleTime: 300_000 });
  const people = overview?.employees.map((r) => r.employee) ?? (data ? [data.employee] : []);
  const departments = [...new Map(people.map((p) => [p.department.id, p.department])).values()].sort((a, b) => a.name.localeCompare(b.name));
  const employee = data?.employee ?? people.find((p) => p.id === id);

  // "today" is the server's business date, never the computer's clock
  const serverTime = data?.server_time ?? overview?.server_time;
  const today = serverTime ? new Date(serverTime).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }) : "";
  const from = range.date_from ?? data?.date_from ?? today;
  const to = range.date_to ?? data?.date_to ?? today;
  const setRange = (first: string, last: string) => setSearch({ from: first, to: last }, { replace: true });
  const shortcut = today ? Object.keys(SHORTCUTS).find((k) => from === shiftDate(today, SHORTCUTS[k][0]) && to === shiftDate(today, SHORTCUTS[k][1])) ?? "" : "";
  const period = !from ? "" : from === to ? formatBusinessDate(from) : `${formatBusinessDate(from)} to ${formatBusinessDate(to)}`;

  const tabs: { value: string; label: string; icon: LucideIcon }[] = [
    { value: "Summary", label: "Summary", icon: LayoutDashboard },
    ...(data?.tabs ?? []).flatMap((t) => [
      { value: t.key, label: t.label, icon: TAB_ICON[t.key] ?? Activity },
      ...(isRm && t.key === "duties" ? RM_TABS.map(([name, icon]) => ({ value: name, label: name, icon })) : []),
    ]),
    ...(data ? [{ value: "kra", label: "KRA", icon: TAB_ICON.kra }] : []),
  ];
  // a tab of another role is not kept when the next employee has no such tab
  const tab = tabs.some((t) => t.value === picked) ? picked : "Summary";
  const recordTab = data?.tabs.find((t) => t.key === tab);

  const exportExcel = async () => {
    setExporting(true);
    setExportError(null);
    try {
      await downloadEmployeeActivity(id, { ...range, ...(tab === "Calls" || tab === "Meetings" ? { party } : {}), ...(tab === "Follow-ups" ? { status, scope } : {}) });
    } catch (e) {
      setExportError(e);
    } finally {
      setExporting(false);
    }
  };

  const props = rm.data && { data: rm.data, range, today };
  const meta = { display: "inline-flex", alignItems: "center", gap: 0.75, color: "text.secondary", fontSize: "0.875rem" };
  return (
    <Stack spacing={2.5}>
      <Breadcrumbs aria-label="Breadcrumb" sx={{ fontSize: "0.875rem" }}>
        <Link component={RouterLink} to={MONITOR} underline="hover" sx={{ color: accent.main, borderRadius: 0.5, ...focusRing }}>CFS Monitor</Link>
        <Typography variant="body2" color="text.secondary">Employee Activity</Typography>
      </Breadcrumbs>

      <Paper component="header" sx={{ ...card, p: { xs: 2, sm: 2.5 } }}>
        <Stack direction={{ xs: "column", sm: "row" }} sx={{ gap: 2, alignItems: { sm: "center" }, justifyContent: "space-between" }}>
          <Stack direction="row" sx={{ gap: 2, alignItems: "center", minWidth: 0 }}>
            {employee ? <PersonAvatar name={employee.full_name} size={52} /> : <Skeleton variant="circular" width={52} height={52} />}
            <Box sx={{ minWidth: 0 }}>
              <Typography variant="h2" component="h1" sx={{ overflowWrap: "anywhere" }}>{employee?.full_name ?? (error ? "Employee Activity" : <Skeleton width={200} aria-label="Loading employee" />)}</Typography>
              <Stack direction="row" sx={{ gap: 2, rowGap: 0.5, flexWrap: "wrap", mt: 0.5 }}>
                {employee && <Box component="span" sx={meta}><Building2 size={15} aria-hidden />{employee.department.name}</Box>}
                {data?.designation && <Box component="span" sx={meta}><BriefcaseBusiness size={15} aria-hidden />{data.designation}</Box>}
                {period && <Box component="span" sx={meta} aria-live="polite"><CalendarDays size={15} aria-hidden />{period} (IST)</Box>}
              </Stack>
            </Box>
          </Stack>
          <Button variant="outlined" size="small" startIcon={<Download size={15} />} onClick={exportExcel} disabled={exporting || !data} sx={{ flexShrink: 0, alignSelf: { xs: "flex-start", sm: "center" } }}>
            {exporting ? "Preparing…" : "Export Excel"}
          </Button>
        </Stack>
      </Paper>

      <Paper role="group" aria-label="Employee and dates" sx={{ ...card, p: 1.5, display: "flex", flexWrap: "wrap", gap: 1.5, alignItems: "center" }}>
        <TextField select label="Employee" fullWidth={false} value={people.some((p) => p.id === id) ? String(id) : ""} sx={{ width: { xs: "100%", sm: 176, lg: 220 } }}
          onChange={(e) => navigate({ pathname: `${MONITOR}/activity/${e.target.value}`, search: search.toString() })}>
          {departments.flatMap((d) => [
            <ListSubheader key={`department-${d.id}`} sx={{ lineHeight: "32px", fontSize: "0.75rem" }}>{d.name}</ListSubheader>,
            ...people.filter((p) => p.department.id === d.id).map((p) => <MenuItem key={p.id} value={String(p.id)}>{p.full_name}</MenuItem>),
          ])}
        </TextField>
        <Segments label="Date shortcuts" value={shortcut} disabled={!today} options={[["today", "Today"], ["yesterday", "Yesterday"], ["week", "Last 7 days"]]}
          onChange={(k) => setRange(shiftDate(today, SHORTCUTS[k][0]), shiftDate(today, SHORTCUTS[k][1]))} />
        <TextField label="From date" type="date" fullWidth={false} value={from} InputLabelProps={{ shrink: true }} sx={dateField}
          onChange={(e) => { const v = e.target.value; if (v) setRange(v, to > v ? to : v); }} />
        <TextField label="To date" type="date" fullWidth={false} value={to} InputLabelProps={{ shrink: true }} sx={dateField}
          onChange={(e) => { const v = e.target.value; if (v) setRange(from && from < v ? from : v, v); }} />
        {data && <Typography variant="caption" color="text.secondary" sx={{ ml: { lg: "auto" } }}>{updating ? "Updating…" : `Updated ${formatTimeIST(data.server_time)}`}</Typography>}
      </Paper>

      <ApiErrorAlert error={exportError} />
      {error ? (
        <ErrorState error={error} onRetry={() => void refetch()} what="this employee's activity" action={<Button size="small" component={RouterLink} to={MONITOR}>Back to CFS Monitor</Button>} />
      ) : (
        <>
          <Box sx={{ borderBottom: 1, borderColor: "divider" }}>
            <Tabs value={tab} onChange={(_, v: string) => setTab(v)} variant="scrollable" scrollButtons="auto" allowScrollButtonsMobile aria-label="Employee activity"
              sx={{ minHeight: 44, "& .MuiTabs-indicator": { bgcolor: accent.main, height: 2 } }}>
              {tabs.map(({ value, label, icon: Icon }) => (
                <Tab key={value} value={value} label={label} icon={<Icon size={16} aria-hidden />} iconPosition="start" id={`activity-tab-${value}`} aria-controls="activity-panel"
                  sx={{ minHeight: 44, px: 1.75, fontWeight: 500, "&.Mui-selected": { color: accent.main, fontWeight: 600 }, "&.Mui-focusVisible": { outline: `2px solid ${accent.main}`, outlineOffset: -2, borderRadius: 1 } }} />
              ))}
            </Tabs>
          </Box>
          <Box role="tabpanel" id="activity-panel" aria-labelledby={`activity-tab-${tab}`} aria-busy={isPending || updating} key={`${id}-${from}-${to}`}>
            {isPending || !data ? (
              <Stack spacing={2.5}><KpiSkeleton count={4} /><ActivityTable caption="Loading activity" columns={["a", "b", "c", "d"].map((key) => ({ key, header: "", render: () => null }))} rows={[]} getRowId={() => ""} loading emptyTitle="" /></Stack>
            ) : (
              <>
                {tab === "Summary" && !isRm && <StaffSummaryTab data={data} range={range} today={today} open={setTab} />}
                {recordTab && <RecordTab key={recordTab.key} data={data} tab={recordTab} range={range} />}
                {tab === "kra" && <KraTab id={id} range={range} />}
                {props && <>
                  {tab === "Summary" && <SummaryTab {...props} />}
                  {tab === "Calls" && <CallsTab {...props} party={party} setParty={setParty} />}
                  {tab === "Meetings" && <MeetingsTab {...props} party={party} setParty={setParty} />}
                  {tab === "Follow-ups" && <FollowUpsTab {...props} scope={scope} setScope={setScope} status={status} setStatus={setStatus} />}
                  {tab === "Pipeline" && <PipelineTab {...props} />}
                  {tab === "Portfolio" && <PortfolioTab {...props} />}
                </>}
              </>
            )}
          </Box>
        </>
      )}
    </Stack>
  );
}
