/** The six tabs of one employee's activity: figures first, then the records behind them. */
import { Box, Link, MenuItem, Stack, TextField, ToggleButton, ToggleButtonGroup, Typography } from "@mui/material";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  BriefcaseBusiness, CalendarCheck, CalendarClock, CalendarX, CircleAlert, CircleCheck, CircleDashed, CircleX, Clock, ClipboardCheck, FileClock,
  ListChecks, PhoneCall, PhoneMissed, PhoneOff, RefreshCw, ThumbsDown, ThumbsUp, UserRound, UserRoundCheck, UsersRound, type LucideIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link as RouterLink } from "react-router-dom";

import { DateTimeText, formatBusinessDate } from "../../../components/DateTimeText";
import {
  activityKey, employeeActivityApi, type ActivityDay, type ActivityFilters, type CallRow, type ClientRow, type EmployeeActivityDetail, type FollowUpRow,
  type FollowUpScope, type FollowUpState, type MeetingRow, type Party, type PipelineRow, type ReviewRow,
} from "./api";
import { targetNote } from "./progress";
import { accent, ActivityTable, ErrorState, focusRing, FollowUpCounts, KpiGrid, Pill, TargetCell, type ActivityColumn, type Tone } from "./ui";

type Status = [label: string, tone: Tone, icon: LucideIcon];
const FOLLOW_UP: Record<FollowUpState, Status> = {
  OVERDUE: ["Overdue", "error", CircleAlert], DUE_TODAY: ["Due today", "warning", Clock], UPCOMING: ["Upcoming", "info", CalendarClock],
  COMPLETED: ["Completed", "success", CircleCheck], COMPLETED_INFERRED: ["Contacted later (inferred)", "neutral", CircleDashed], RESCHEDULED: ["Rescheduled", "neutral", RefreshCw], CANCELLED: ["No longer needed", "neutral", CircleX],
};
const MEETING: Record<MeetingRow["status"], Status> = {
  HELD: ["Held", "success", CircleCheck], SCHEDULED: ["Scheduled", "info", CalendarClock], NOT_HELD: ["Not held", "warning", CalendarX], CANCELLED: ["Cancelled", "neutral", CircleX],
};
const RESULT: Record<PipelineRow["result"], Status> = { OPEN: ["Open", "info", CircleDashed], CONVERTED: ["Converted", "success", CircleCheck], CLOSED: ["Closed", "neutral", CircleX] };
const REVIEW_STATE: Record<string, Status> = {
  overdue: ["Overdue", "error", CircleAlert], due: ["Due this month", "warning", Clock], in_progress: ["In progress", "info", FileClock], submitted: ["Submitted", "info", FileClock],
  not_due: ["Not due", "success", CircleCheck], inactive: ["Inactive client", "neutral", CircleX],
};
const REVIEW: Record<string, [Tone, LucideIcon]> = { APPROVED: ["success", CircleCheck], REJECTED: ["error", CircleX], RETURNED: ["warning", RefreshCw] };
/** Outcomes chosen from a list. Client calls have an outcome typed in words, which is shown as written. */
const OUTCOME: Record<string, [Tone, LucideIcon]> = {
  CONNECTED_INTERESTED: ["success", ThumbsUp], INTERESTED: ["success", ThumbsUp], CONNECTED: ["success", PhoneCall],
  CONNECTED_NOT_INTERESTED: ["neutral", ThumbsDown], NOT_INTERESTED: ["neutral", ThumbsDown],
  BUSY_CALL_BACK: ["warning", Clock], CALLBACK: ["warning", Clock], NO_ANSWER: ["warning", PhoneMissed], SWITCHED_OFF: ["warning", PhoneOff], WRONG_NUMBER: ["error", PhoneOff],
};
const KIND: Record<PipelineRow["kind"], string> = { LEAD: "Lead", CLIENT_OPPORTUNITY: "Client opportunity", BUSINESS_LEAD: "Business Lead" };
const PARTY: Record<Party, Status> = { LEAD: ["Lead", "info", UserRound], CLIENT: ["Existing client", "neutral", UserRoundCheck] };

const pill = ([label, tone, icon]: Status) => <Pill tone={tone} icon={icon}>{label}</Pill>;
const dash = <Box component="span" sx={{ color: "text.disabled" }}>—</Box>;
const small = (value: ReactNode) => <Typography variant="caption" color="text.secondary" component="div">{value}</Typography>;
const time = (value: string | null) => (value ? <Box component="span" sx={{ whiteSpace: "nowrap" }}><DateTimeText value={value} /></Box> : dash);
const day = (value: string | null) => (value ? <Box component="span" sx={{ whiteSpace: "nowrap" }}>{formatBusinessDate(value)}</Box> : dash);
/** Typed notes keep their line breaks and are never cut off. */
const text = (value: string) => (value ? <Box sx={{ whiteSpace: "pre-wrap", minWidth: { sm: 160 }, maxWidth: 380, overflowWrap: "anywhere" }}>{value}</Box> : dash);
const strong = (name: string, ref: string) => <Box sx={{ minWidth: { sm: 130 } }}><Box component="span" sx={{ fontWeight: 600 }}>{name}</Box>{small(ref)}</Box>;
const who = (r: { party_name: string; party_ref: string; party: Party }) => <Stack sx={{ alignItems: "flex-start", gap: 0.5 }}>{strong(r.party_name, r.party_ref)}{pill(PARTY[r.party])}</Stack>;
const next = (at: string | null, state: FollowUpState | "") => (at ? <Stack sx={{ alignItems: "flex-start", gap: 0.5 }}>{time(at)}{state && pill(FOLLOW_UP[state])}</Stack> : dash);
const outcome = (r: CallRow) => {
  if (!r.outcome_code) return text(r.outcome);
  const [tone, icon] = OUTCOME[r.outcome_code] ?? ["neutral", PhoneCall];
  return <Pill tone={tone} icon={icon}>{r.outcome}</Pill>;
};

const CALLS: ActivityColumn<CallRow>[] = [
  { key: "party", header: "Lead / client", render: who },
  { key: "at", header: "Call time", render: (r) => <>{time(r.at)}{small(<>Logged {time(r.logged_at)}</>)}</> },
  { key: "by", header: "Employee", render: (r) => r.employee_name },
  { key: "outcome", header: "Outcome", render: (r) => <>{outcome(r)}{!r.counted && small("Same call as another row, not counted twice")}</> },
  { key: "notes", header: "Discussion notes", render: (r) => text(r.notes) },
  { key: "next", header: "Next follow-up", render: (r) => next(r.next_followup_at, r.followup_status) },
];
const MEETINGS: ActivityColumn<MeetingRow>[] = [
  { key: "party", header: "Lead / client", render: who },
  { key: "at", header: "Date and time", render: (r) => <>{time(r.at)}{small([r.kind, r.mode].filter(Boolean).join(" · "))}</> },
  { key: "status", header: "Status", render: (r) => <Stack sx={{ alignItems: "flex-start", gap: 0.5 }}>{pill(MEETING[r.status])}{small(r.counted ? "Counts to target" : "Not counted to target")}</Stack> },
  { key: "outcome", header: "Outcome", render: (r) => <>{r.outcome ? text(r.outcome) : r.status === "HELD" ? <Box component="span" sx={{ color: "text.secondary" }}>Not recorded</Box> : dash}{r.cancel_reason && small(`Cancel reason: ${r.cancel_reason}`)}</> },
  { key: "notes", header: "Notes", render: (r) => <>{text(r.notes)}{r.notes && r.source === "APPOINTMENT" && small("Written when it was booked")}{r.purpose && small(`Purpose: ${r.purpose}`)}</> },
  { key: "next", header: "Next follow-up", render: (r) => next(r.next_followup_at, r.followup_status) },
];
const FOLLOW_UPS: ActivityColumn<FollowUpRow>[] = [
  { key: "party", header: "Lead / client", render: who },
  { key: "due", header: "Due", render: (r) => time(r.due_at) },
  { key: "status", header: "Status", render: (r) => <>{pill(FOLLOW_UP[r.status])}{r.reason && small(r.reason)}</> },
  { key: "done", header: "Completed", render: (r) => (r.status === "COMPLETED_INFERRED" ? <>Not recorded{small(<>Later contact {time(r.later_contact_at)}</>)}</> : r.status === "COMPLETED" && !r.completed_at ? "Time not recorded" : time(r.completed_at)) },
  { key: "set", header: "Set on", render: (r) => time(r.set_at) },
  { key: "notes", header: "Notes", render: (r) => text(r.notes) },
];
const pipelineColumns = (now: string): ActivityColumn<PipelineRow>[] => [
  { key: "name", header: "Lead / client", render: (r) => strong(r.name, `${r.ref} · ${KIND[r.kind]}`) },
  { key: "stage", header: "Current stage", render: (r) => r.stage },
  { key: "result", header: "Status", render: (r) => <>{pill(RESULT[r.result])}{r.closed_on && small(formatBusinessDate(r.closed_on))}</> },
  { key: "last", header: "Last outcome", render: (r) => <>{text(r.last_outcome)}{r.last_contact_at && small(time(r.last_contact_at))}</> },
  { key: "note", header: "Last note", render: (r) => text(r.last_note) },
  { key: "next", header: "Next follow-up", render: (r) => next(r.next_followup_at, r.next_followup_at && new Date(r.next_followup_at) < new Date(now) ? "OVERDUE" : "") },
];
const CLIENTS: ActivityColumn<ClientRow>[] = [
  { key: "name", header: "Client", render: (r) => <><Link component={RouterLink} to={`/clients/${r.id}`} underline="hover" sx={{ color: accent.main, fontWeight: 600, borderRadius: 0.5, ...focusRing }}>{r.name}</Link>{small(r.client_code)}</> },
  { key: "kyc", header: "KYC", render: (r) => r.kyc_status },
  { key: "last", header: "Last completed review", render: (r) => day(r.last_approved_review_date) },
  { key: "due", header: "Next review due", render: (r) => day(r.review_due_on) },
  { key: "state", header: "Review position", render: (r) => pill(REVIEW_STATE[r.review_state] ?? [r.review_state, "neutral", CircleDashed]) },
];
const REVIEWS: ActivityColumn<ReviewRow>[] = [
  { key: "client", header: "Client", render: (r) => strong(r.client_name, r.client_code) },
  { key: "date", header: "Review date", render: (r) => day(r.review_date) },
  { key: "status", header: "Status", render: (r) => { const [tone, icon] = REVIEW[r.status] ?? ["info", FileClock]; return <Pill tone={tone} icon={icon}>{r.status_label}</Pill>; } },
  { key: "submitted", header: "Submitted", render: (r) => time(r.submitted_at) },
  { key: "decided", header: "Decided", render: (r) => time(r.decided_at) },
];
const dailyColumns = (today: string): ActivityColumn<ActivityDay>[] => [
  { key: "date", header: "Date", render: (d) => <Box component="span" sx={{ fontWeight: 600, whiteSpace: "nowrap" }}>{formatBusinessDate(d.date)}</Box> },
  { key: "calls", header: "Calls", width: 130, render: (d) => <TargetCell label="Calls" actual={d.calls} target={d.calls_target.value} note={targetNote(d.calls_target)} over={d.date < today} /> },
  { key: "lead", header: "Lead calls", align: "right", render: (d) => d.lead_calls },
  { key: "client", header: "Client calls", align: "right", render: (d) => d.client_calls },
  { key: "meetings", header: "Meetings", width: 120, render: (d) => <TargetCell label="Meetings" actual={d.meetings} target={d.meetings_target.value} note={targetNote(d.meetings_target)} over={d.date < today} /> },
  { key: "tasks", header: "Responsibilities", width: 130, render: (d) => <TargetCell label="Responsibilities" actual={d.responsibilities_completed} target={d.responsibilities_expected} note="None scheduled" over={d.date < today} /> },
  { key: "due", header: "Follow-ups", render: (d) => <Stack direction="row" sx={{ gap: 0.75, flexWrap: "wrap" }}><FollowUpCounts due={d.follow_ups_due} completed={d.follow_ups_completed} inferred={d.follow_ups_completed_inferred} />{d.follow_ups_overdue > 0 && <Pill tone="error">{d.follow_ups_overdue} overdue</Pill>}</Stack> },
  { key: "reviews", header: "Portfolio reviews", align: "right", render: (d) => d.reviews_completed },
];

export interface TabProps { data: EmployeeActivityDetail; range: ActivityFilters; today: string; }

const Heading = ({ children, note }: { children: ReactNode; note?: ReactNode }) => (
  <Box><Typography component="h2" sx={{ fontWeight: 600, fontSize: "1.0625rem" }}>{children}</Typography>{note && <Typography variant="body2" color="text.secondary">{note}</Typography>}</Box>
);

/** What the dates mean on this tab, and what CFS does not store. */
const Basis = ({ children }: { children: ReactNode }) => <Typography variant="caption" color="text.secondary" component="p" sx={{ m: 0 }}>{children}</Typography>;

/** One server-paginated list. Its parent remounts it (key) when the employee or filters change. */
function Rows<T extends { id: number }>({ id, tab, filters, columns, caption, emptyTitle, emptyHint, emptyIcon }: {
  id: number; tab: string; filters: ActivityFilters; columns: ActivityColumn<T>[]; caption: string; emptyTitle: string; emptyHint?: string; emptyIcon: LucideIcon;
}) {
  const [page, setPage] = useState(0);
  const query = { ...filters, page: page + 1 };
  const { data, error, isPending, isPlaceholderData, refetch } = useQuery({
    queryKey: activityKey("rows", id, tab, query), queryFn: () => employeeActivityApi.rows<T>(id, tab, query), placeholderData: keepPreviousData,
  });
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} what={caption.toLowerCase()} />;
  return (
    <ActivityTable caption={caption} columns={columns} rows={data?.results ?? []} getRowId={(r) => `${"source" in r ? r.source : "kind" in r ? r.kind : ""}-${r.id}`}
      loading={isPending} updating={isPlaceholderData} total={data?.count ?? 0} page={page} onPageChange={setPage} emptyTitle={emptyTitle} emptyHint={emptyHint} emptyIcon={emptyIcon} />
  );
}

const segment = { bgcolor: "background.paper", "& .MuiToggleButton-root": { px: 1.5, py: 0.625, textTransform: "none", fontWeight: 500, ...focusRing,
  "&.Mui-selected, &.Mui-selected:hover": { bgcolor: accent.soft, color: accent.main, fontWeight: 600 } } };
/** A small segmented control, used for the date shortcuts and the list filters. */
export function Segments({ label, value, options, onChange, disabled }: { label: string; value: string; options: [string, string][]; onChange: (v: string) => void; disabled?: boolean }) {
  return (
    <ToggleButtonGroup exclusive size="small" aria-label={label} value={value} disabled={disabled} onChange={(_, v: string | null) => v !== null && onChange(v)} sx={[segment, { maxWidth: "100%", overflowX: "auto" }]}>
      {options.map(([v, name]) => <ToggleButton key={v} value={v} sx={{ whiteSpace: "nowrap", flexShrink: 0 }}>{name}</ToggleButton>)}
    </ToggleButtonGroup>
  );
}
const PARTIES: [string, string][] = [["ALL", "All"], ["LEAD", "Leads"], ["CLIENT", "Existing clients"]];

export function SummaryTab({ data, today }: TabProps) {
  const { summary: s, daily } = data;
  const over = data.date_to < today;
  const [page, setPage] = useState(0);
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Performance against target" items={[
        { label: "Calls", icon: PhoneCall, value: s.calls.total, target: s.calls.target.value, over, hint: targetNote(s.calls.target) ?? `${s.calls.lead} lead · ${s.calls.client} existing client` },
        { label: "Meetings", icon: UsersRound, value: s.meetings.completed, target: s.meetings.target.value, over, hint: targetNote(s.meetings.target) ?? `${s.meetings.recorded} recorded as held` },
        { label: "Responsibilities", icon: ListChecks, value: s.responsibilities.completed, target: s.responsibilities.expected, over, hint: s.responsibilities.expected === null ? "None scheduled in these dates" : "Scheduled daily responsibilities" },
      ]} />
      <KpiGrid label="Activity totals" items={[
        { label: "Overdue follow-ups", now: true, icon: CircleAlert, value: s.follow_ups.overdue_now, tone: s.follow_ups.overdue_now ? "error" : "success", hint: s.follow_ups.overdue_now ? "Any due date" : "Nothing overdue" },
        { label: "Follow-ups completed", icon: CircleCheck, value: s.follow_ups.completed, tone: "success", hint: `${s.follow_ups.due} due in these dates · ${s.follow_ups.completed_inferred} contacted later (inferred)` },
        { label: "Open pipeline", now: true, icon: BriefcaseBusiness, value: s.pipeline.open, hint: `In these dates: ${s.pipeline.converted} converted · ${s.pipeline.closed} closed` },
        { label: "Portfolio reviews", icon: ClipboardCheck, value: s.portfolio.reviews_completed, hint: `${s.portfolio.clients} clients assigned now` },
      ]} />
      <Heading>Daily activity</Heading>
      <ActivityTable caption="Daily activity" columns={dailyColumns(today)} rows={daily.slice(page * 31, page * 31 + 31)} getRowId={(d) => d.date} loading={false}
        total={daily.length} page={page} pageSize={31} onPageChange={setPage} emptyTitle="No dates in this range" />
    </Stack>
  );
}

export function CallsTab({ data, range, today, party, setParty }: TabProps & { party: string; setParty: (v: string) => void }) {
  const { summary: { calls }, insights: { calls: more } } = data;
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Call figures" items={[
        { label: "Total calls", icon: PhoneCall, value: calls.total, target: calls.target.value, over: data.date_to < today, hint: targetNote(calls.target) },
        { label: "Lead calls", icon: UserRound, value: calls.lead },
        { label: "Existing client calls", icon: UserRoundCheck, value: calls.client },
        { label: "People called", icon: UsersRound, value: more.people, hint: "Different leads and clients" },
        { label: "Follow-up set", icon: CalendarClock, value: more.with_follow_up, hint: "Calls with a next date" },
      ]} />
      <Stack direction="row" sx={{ gap: 1.5, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
        <Segments label="Lead or client" value={party || "ALL"} options={PARTIES} onChange={(v) => setParty(v === "ALL" ? "" : v)} />
        {more.by_outcome.length > 0 && (
          <Stack direction="row" role="group" aria-label="Chosen outcomes" sx={{ gap: 0.75, flexWrap: "wrap" }}>
            {more.by_outcome.map((o) => { const [tone, icon] = OUTCOME[o.code] ?? ["neutral", PhoneCall]; return <Pill key={`${o.code}-${o.label}`} tone={tone} icon={icon}>{o.label}: {o.count}</Pill>; })}
          </Stack>
        )}
      </Stack>
      <Basis>Dates follow the time each call was logged, as in KRA R08. Call duration is not recorded in CFS.</Basis>
      <Rows<CallRow> key={party} id={data.employee.id} tab="calls" filters={{ ...range, party }} columns={CALLS} caption="Calls" emptyIcon={PhoneOff}
        emptyTitle="No calls in these dates" emptyHint="Calls appear here on the day they are logged." />
    </Stack>
  );
}

export function MeetingsTab({ data, range, today, party, setParty }: TabProps & { party: string; setParty: (v: string) => void }) {
  const { summary: { meetings }, insights: { meetings: more } } = data;
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Meeting figures" items={[
        { label: "Counted meetings", icon: UsersRound, value: meetings.completed, target: meetings.target.value, over: data.date_to < today, hint: targetNote(meetings.target) ?? "In person or video, one per client a day" },
        { label: "Held", icon: CircleCheck, value: more.held, tone: "success", hint: `With ${more.people} ${more.people === 1 ? "person" : "people"}` },
        { label: "Scheduled", icon: CalendarClock, value: more.scheduled },
        { label: "Not held", icon: CalendarX, value: more.not_held, tone: more.not_held ? "warning" : "neutral" },
        { label: "Cancelled", icon: CircleX, value: more.cancelled, tone: "neutral" },
      ]} />
      <Box><Segments label="Lead or client" value={party || "ALL"} options={PARTIES} onChange={(v) => setParty(v === "ALL" ? "" : v)} /></Box>
      <Basis>Dates follow the day the meeting took place or is booked for, as in KRA R11. CFS stores a next follow-up date for a meeting but no separate next action, and no outcome for a booked meeting.</Basis>
      <Rows<MeetingRow> key={party} id={data.employee.id} tab="meetings" filters={{ ...range, party }} columns={MEETINGS} caption="Meetings" emptyIcon={CalendarX}
        emptyTitle="No meetings in these dates" emptyHint="Logged meetings and bookings appear on the day they take place." />
    </Stack>
  );
}

export function FollowUpsTab({ data, range, scope, setScope, status, setStatus }: TabProps & {
  scope: FollowUpScope; setScope: (v: FollowUpScope) => void; status: string; setStatus: (v: string) => void;
}) {
  const f = data.summary.follow_ups;
  const states = (Object.keys(FOLLOW_UP) as FollowUpState[]).slice(0, scope === "OPEN_NOW" ? 3 : undefined);
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Follow-up figures" items={[
        { label: "Overdue", now: true, icon: CircleAlert, value: f.overdue_now, tone: f.overdue_now ? "error" : "success", hint: "Any due date" },
        { label: "Due today", now: true, icon: Clock, value: f.due_today_now, tone: f.due_today_now ? "warning" : "neutral", hint: "Still open" },
        { label: "Upcoming", now: true, icon: CalendarClock, value: f.upcoming_now, hint: "After today" },
        { label: "Completed", icon: CircleCheck, value: f.completed, tone: "success", hint: `Recorded as done, of ${f.due} due in these dates` },
        { label: "Contacted later (inferred)", icon: CircleDashed, value: f.completed_inferred, tone: "neutral", hint: "Not recorded as done" },
      ]} />
      <Stack direction="row" sx={{ gap: 1.5, flexWrap: "wrap", alignItems: "center" }}>
        <Segments label="Which follow-ups" value={scope} options={[["DUE_IN_RANGE", "Due in these dates"], ["OPEN_NOW", "All open now"]]} onChange={(v) => { setScope(v as FollowUpScope); setStatus(""); }} />
        <TextField select label="Status" value={status} onChange={(e) => setStatus(e.target.value)} fullWidth={false} sx={{ minWidth: 180, bgcolor: "background.paper" }}>
          <MenuItem value="">All statuses</MenuItem>
          {states.map((s) => <MenuItem key={s} value={s}>{FOLLOW_UP[s][0]}</MenuItem>)}
        </TextField>
        <Typography variant="caption" color="text.secondary" sx={{ flex: "1 1 260px" }}>Most lead and client follow-ups have no done mark in CFS. "Contacted later (inferred)" only means a later contact was logged with the same person; it does not confirm the follow-up was completed.</Typography>
      </Stack>
      <Rows<FollowUpRow> key={`${scope}-${status}`} id={data.employee.id} tab="follow-ups" filters={{ ...range, status, scope }} columns={FOLLOW_UPS} caption="Follow-ups" emptyIcon={CalendarCheck}
        emptyTitle="No follow-ups here" emptyHint={scope === "OPEN_NOW" ? "Nothing is open for this employee." : "Nothing was due in these dates. Choose All open now to see every open follow-up."} />
    </Stack>
  );
}

export function PipelineTab({ data, range }: TabProps) {
  const { summary: { pipeline: p }, insights: { pipeline: more } } = data;
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Pipeline figures" items={[
        { label: "Open", now: true, icon: BriefcaseBusiness, value: p.open },
        { label: "Follow-up overdue", now: true, icon: CircleAlert, value: more.overdue, tone: more.overdue ? "error" : "success" },
        { label: "No follow-up set", now: true, icon: CircleDashed, value: more.no_follow_up, tone: more.no_follow_up ? "warning" : "neutral" },
        { label: "Converted", icon: CircleCheck, value: p.converted, tone: "success", hint: "In these dates" },
        { label: "Closed", icon: CircleX, value: p.closed, tone: "neutral", hint: "In these dates" },
      ]} />
      {more.by_stage.length > 0 && (
        <Stack direction="row" role="group" aria-label="Open items by stage" sx={{ gap: 0.75, flexWrap: "wrap" }}>{more.by_stage.map((s) => <Pill key={s.label}>{s.label}: {s.count}</Pill>)}</Stack>
      )}
      <Basis>Open items, stages and follow-ups are the current position, not that of the chosen dates. Only converted and closed items follow the dates.</Basis>
      <Rows<PipelineRow> id={data.employee.id} tab="pipeline" filters={range} columns={pipelineColumns(data.server_time)} caption="Pipeline" emptyIcon={BriefcaseBusiness}
        emptyTitle="No pipeline items" emptyHint="Open leads and opportunities appear here, with anything converted or closed in these dates." />
    </Stack>
  );
}

export function PortfolioTab({ data, range }: TabProps) {
  const { summary: { portfolio: p }, insights: { portfolio: more } } = data;
  const list = { id: data.employee.id, filters: range };
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Portfolio figures" items={[
        { label: "Clients assigned", now: true, icon: UsersRound, value: p.clients, hint: "Active clients" },
        { label: "Reviews completed", icon: ClipboardCheck, value: p.reviews_completed, tone: "success", hint: `${p.reviews} dated in these dates` },
        { label: "Reviews overdue", now: true, icon: CircleAlert, value: more.overdue, tone: more.overdue ? "error" : "success" },
        { label: "Due this month", now: true, icon: Clock, value: more.due, tone: more.due ? "warning" : "neutral" },
        { label: "In progress", now: true, icon: FileClock, value: more.in_progress + more.submitted, hint: `${more.submitted} submitted` },
      ]} />
      <Heading note="By review date.">Portfolio reviews in these dates</Heading>
      <Rows<ReviewRow> {...list} tab="reviews" columns={REVIEWS} caption="Portfolio reviews" emptyIcon={ClipboardCheck} emptyTitle="No portfolio reviews in these dates" />
      <Heading note="The current list and review position, not that of the chosen dates. A past client list is not stored.">Assigned clients (now)</Heading>
      <Rows<ClientRow> {...list} tab="clients" columns={CLIENTS} caption="Assigned clients" emptyIcon={UsersRound} emptyTitle="No clients are assigned" />
    </Stack>
  );
}
