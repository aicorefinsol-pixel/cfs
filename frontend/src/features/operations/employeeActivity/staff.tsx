/** What every department's Employee Activity page shares: the records of a tab, the summary and the
 * KRA. The backend names the columns and counts the figures; nothing is worked out here. */
import { Box, Button, Link, Paper, Skeleton, Stack, Typography } from "@mui/material";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  Activity, ArrowRightLeft, BriefcaseBusiness, CircleAlert, CircleCheck, CircleDashed, CircleDot, CircleX, Clapperboard, Clock, FileText, Files, Inbox, ListChecks, LogIn,
  MessagesSquare, Paperclip, PhoneCall, Receipt, RefreshCw, Target, UserRound, UserRoundPlus, UsersRound, type LucideIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import { formatBusinessDate, formatIST, formatTimeIST } from "../../../components/DateTimeText";
import {
  activityKey, staffApi, type ActivityFilters, type CellValue, type FileLink, type KraLine, type RecordState, type StaffColumn, type StaffDay, type StaffDetail,
  type StaffKpi, type StaffKra, type StaffRecord, type StaffTab,
} from "./api";
import { Segments } from "./tabs";
import { accent, ActivityTable, card, ErrorState, focusRing, KpiGrid, NowTag, Pill, TargetCell, type ActivityColumn, type Kpi, type Tone } from "./ui";

export const TAB_ICON: Record<string, LucideIcon> = {
  duties: ListChecks, leads: UserRound, cases: BriefcaseBusiness, communications: MessagesSquare, policies: FileText, renewals: RefreshCw, contacts: PhoneCall,
  hiring: UserRoundPlus, iaps: UsersRound, attendance: LogIn, content: Clapperboard, handover: ArrowRightLeft, requests: Inbox, transactions: Receipt, documents: Files,
  pending: Clock, kra: Target,
};
const STATE: Record<RecordState, [label: string, tone: Tone, icon: LucideIcon]> = {
  OVERDUE: ["Overdue", "error", CircleAlert], OPEN: ["Open", "info", CircleDashed], DONE: ["Done", "success", CircleCheck], CLOSED: ["Closed", "neutral", CircleX],
  INFO: ["Recorded", "neutral", CircleDot],
};
const STATES = Object.keys(STATE) as RecordState[];

const muted = (value: ReactNode) => <Box component="span" sx={{ color: "text.secondary" }}>{value}</Box>;
const dash = <Box component="span" sx={{ color: "text.disabled" }}>—</Box>;
const small = (value: ReactNode) => <Typography variant="caption" color="text.secondary" component="div">{value}</Typography>;
const nowrap = (value: ReactNode) => <Box component="span" sx={{ whiteSpace: "nowrap" }}>{value}</Box>;
const money = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2, minimumFractionDigits: 0 });
const figure = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
/** A due date may be a whole day or a time. This is that moment inside a sentence. */
const dueText = (value: string) => nowrap(value.length === 10 ? formatBusinessDate(value) : formatIST(value));
const when = (value: string) => {
  if (value.length === 10) return nowrap(formatBusinessDate(value));
  const [date, ...time] = formatIST(value).split(", ");
  return <Box component="time" dateTime={value} sx={{ whiteSpace: "nowrap" }}>{date}{time.length > 0 && <Typography variant="caption" color="text.secondary" component="span" sx={{ display: "block" }}>{time.join(", ")}</Typography>}</Box>;
};

function files(list: FileLink[]) {
  if (!list.length) return dash;
  return (
    <Stack sx={{ gap: 0.75, alignItems: "flex-start" }}>
      {list.map((f) => (
        <Box key={f.url} sx={{ minWidth: 0 }}><Link href={f.url} target="_blank" rel="noopener" underline="hover" title={f.name}
          sx={{ display: "inline-flex", alignItems: "center", gap: 0.5, maxWidth: 200, color: accent.main, fontSize: "0.8125rem", borderRadius: 0.5, ...focusRing }}>
          <Paperclip size={13} aria-hidden style={{ flexShrink: 0 }} /><Box component="span" sx={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{f.name}</Box>
        </Link>{small(`Uploaded by: ${f.by}`)}</Box>
      ))}
    </Stack>
  );
}

function cell(value: CellValue | undefined, type: string): ReactNode {
  if (Array.isArray(value)) return files(value);
  if (value === null || value === undefined || value === "") return dash;
  if (type === "datetime" || type === "date") return when(String(value));
  if (type === "money") return nowrap(money.format(Number(value)));
  if (type === "number") return figure.format(Number(value));
  if (type === "long") return <Box sx={{ whiteSpace: "pre-wrap", minWidth: { sm: 116 }, maxWidth: 360, overflowWrap: "anywhere" }}>{String(value)}</Box>;
  return value === "Not recorded" ? muted(value) : String(value);
}

const statusPill = (r: StaffRecord) => <Pill tone={STATE[r.state][1]} icon={STATE[r.state][2]}>{String(r.cells.status)}</Pill>;

/** Shown in small print under another column's text, so that the files stay in view: {column: under}. */
const UNDER: Record<string, string> = { source: "work", reported_by: "report", category: "title" };

/** The backend's columns as table columns; a reference sits under its title instead of taking a column. */
function toColumns(columns: StaffColumn[]): ActivityColumn<StaffRecord>[] {
  const has = (key: string) => columns.some((c) => c.key === key);
  const under = (key: string) => columns.find((c) => UNDER[c.key] === key);
  return columns.filter((c) => c.key !== "reference" && !(UNDER[c.key] && has(UNDER[c.key]))).map((c, i) => ({
    key: c.key, header: c.label, align: c.type === "money" || c.type === "number" ? "right" as const : undefined,
    render: (r) => {
      if (c.type === "status") return statusPill(r);
      const extra = under(c.key);
      if (i > 0 && extra && r.cells[extra.key]) return <>{cell(r.cells[c.key], c.type)}{small(`${extra.label}: ${String(r.cells[extra.key])}`)}</>;
      if (i > 0) return cell(r.cells[c.key], c.type);
      return <Box sx={{ minWidth: { sm: 150 }, maxWidth: { sm: 300 }, overflowWrap: "anywhere" }}><Box component="span" sx={{ fontWeight: 600 }}>{cell(r.cells[c.key], c.type)}</Box>{has("reference") && r.cells.reference && small(String(r.cells.reference))}{under(c.key) && r.cells[under(c.key)!.key] && small(String(r.cells[under(c.key)!.key]))}</Box>;
    },
  }));
}

/** One table of a tab, filtered and paged by the backend. Its parent remounts it when the view changes. */
function Records({ id, tab, view, range }: { id: number; tab: StaffTab; view: StaffTab["views"][number]; range: ActivityFilters }) {
  const [state, setState] = useState("");
  const [page, setPage] = useState(0);
  const query = { ...range, state, page: page + 1 };
  const { data, error, isPending, isPlaceholderData, refetch } = useQuery({
    queryKey: activityKey("staff-records", id, tab.key, view.key, query), queryFn: () => staffApi.records(id, tab.key, view.key, query), placeholderData: keepPreviousData,
  });
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} what={view.label.toLowerCase()} />;
  const present = STATES.filter((s) => data?.states[s]);
  const total = present.reduce((sum, s) => sum + (data?.states[s] ?? 0), 0);
  const loadingColumns = ["a", "b", "c", "d", "e"].map((key) => ({ key, header: "", render: () => null }));
  return (
    <Stack spacing={1.5}>
      {(present.length > 1 || view.note) && (
        <Stack direction="row" sx={{ gap: 1.5, flexWrap: "wrap", alignItems: "center" }}>
          {present.length > 1 && <Segments label="Status filter" value={state || "ALL"} onChange={(v) => { setState(v === "ALL" ? "" : v); setPage(0); }}
            options={[["ALL", `All ${total}`], ...present.map((s): [string, string] => [s, `${view.state_labels[s] ?? STATE[s][0]} ${data?.states[s]}`])]} />}
          {view.note && <Typography variant="caption" color="text.secondary" sx={{ flex: "1 1 260px" }}>{view.note}</Typography>}
        </Stack>
      )}
      <ActivityTable caption={view.label} columns={data ? toColumns(data.columns) : loadingColumns} rows={data?.results ?? []} getRowId={(r) => r.id} loading={isPending} updating={isPlaceholderData}
        total={data?.count ?? 0} page={page} onPageChange={setPage} emptyTitle={view.empty} emptyIcon={TAB_ICON[tab.key]} />
    </Stack>
  );
}

const toCard = (k: StaffKpi): Kpi => ({ label: k.label, value: k.value, now: k.now, tone: k.tone === "neutral" ? (k.now ? "neutral" : "info") : k.tone, icon: TAB_ICON[k.tab] ?? Activity });

/** A role tab: its own figures, then its tables (a small switch when there is more than one). */
export function RecordTab({ data, tab, range }: { data: StaffDetail; tab: StaffTab; range: ActivityFilters }) {
  const [chosen, setChosen] = useState(tab.views[0].key);
  const view = tab.views.find((v) => v.key === chosen) ?? tab.views[0];
  const cards = data.kpis.filter((k) => k.tab === tab.key).map(toCard);
  return (
    <Stack spacing={2.5}>
      {cards.length > 1 && <KpiGrid label={`${tab.label} figures`} items={cards} />}
      {tab.views.length > 1 && <Box sx={{ overflowX: "auto", pb: 0.25 }}><Segments label={`${tab.label} lists`} value={view.key} options={tab.views.map((v) => [v.key, v.label])} onChange={setChosen} /></Box>}
      <Records key={view.key} id={data.employee.id} tab={tab} view={view} range={range} />
    </Stack>
  );
}

// --- summary --------------------------------------------------------------------------------------

function Panel({ title, tag, action, children }: { title: string; tag?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <Paper component="section" aria-label={title} sx={{ ...card, minWidth: 0, display: "flex", flexDirection: "column" }}>
      <Stack direction="row" sx={{ alignItems: "center", gap: 1, px: 2, py: 1.25, borderBottom: 1, borderColor: "divider", minHeight: 52 }}>
        <Typography component="h2" sx={{ fontWeight: 600, fontSize: "1rem" }}>{title}</Typography>{tag}
        <Box sx={{ ml: "auto" }}>{action}</Box>
      </Stack>
      {children}
    </Paper>
  );
}

const Quiet = ({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) => (
  <Stack direction="row" sx={{ alignItems: "center", gap: 1.25, px: 2, py: 3, color: "text.secondary" }}><Icon size={18} aria-hidden style={{ flexShrink: 0 }} /><Typography variant="body2">{children}</Typography></Stack>
);
const panelButton = { color: accent.main, minWidth: 0, ...focusRing };

function Attention({ data, open }: { data: StaffDetail; open: () => void }) {
  return (
    <Panel title="Needs attention" tag={<NowTag />} action={data.pending.open > data.attention.length && <Button size="small" sx={panelButton} onClick={open}>View all {data.pending.open}</Button>}>
      {data.attention.length === 0 ? <Quiet icon={CircleCheck}>Nothing is pending.</Quiet> : (
        <Box component="ul" sx={{ listStyle: "none", m: 0, p: 0 }}>
          {data.attention.map((r) => (
            <Box component="li" key={r.id} sx={{ display: "flex", gap: 1.5, alignItems: "flex-start", justifyContent: "space-between", px: 2, py: 1.25, "& + li": { borderTop: 1, borderColor: "divider" } }}>
              <Box sx={{ minWidth: 0 }}>
                <Typography variant="body2" sx={{ fontWeight: 600, overflowWrap: "anywhere" }}>{String(r.cells.title)}</Typography>
                {small(<>{[r.cells.kind, r.cells.reference].filter(Boolean).join(" · ")}{r.cells.due_at && <> · Due {dueText(String(r.cells.due_at))}</>}</>)}
              </Box>
              {statusPill(r)}
            </Box>
          ))}
        </Box>
      )}
    </Panel>
  );
}

const useKra = (id: number, range: ActivityFilters) => useQuery({ queryKey: activityKey("staff-kra", id, range), queryFn: () => staffApi.kra(id, range), placeholderData: keepPreviousData });
const monthName = (value: string) => new Date(`${value}T12:00:00+05:30`).toLocaleDateString("en-IN", { month: "long", year: "numeric", timeZone: "Asia/Kolkata" });
const amount = (value: number | null, unit: string) => (value === null ? "—" : `${unit === "INR" || unit === "₹" ? "₹" : ""}${figure.format(value)}${unit === "%" || unit === "PERCENT" ? "%" : ""}`);
/** Achievement comes from the KRA engine, which already knows when lower is better. */
const lineTone = (l: KraLine, provisional: boolean): Tone => ((l.achievement_pct ?? 0) >= 100 ? "success" : provisional ? "info" : "warning");

function Achievement({ line, provisional }: { line: KraLine; provisional: boolean }) {
  if (line.achievement_pct === null) return dash;
  const pct = Math.round(line.achievement_pct);
  const tone = lineTone(line, provisional);
  return (
    <Box sx={{ minWidth: 96 }}>
      <Typography component="span" variant="body2" sx={{ fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>{pct}%</Typography>
      <Box role="progressbar" aria-label={`${line.name} achievement`} aria-valuenow={Math.min(100, pct)} aria-valuemin={0} aria-valuemax={100} sx={{ mt: 0.5, height: 4, borderRadius: 4, bgcolor: "#E6EAF1", overflow: "hidden" }}>
        <Box sx={{ height: 1, width: `${Math.max(0, Math.min(100, pct))}%`, bgcolor: tone === "success" ? "#1E6B3C" : tone === "warning" ? "#8A5200" : accent.main }} />
      </Box>
    </Box>
  );
}

/** Actuals always run to the engine's own cut-off, which can be later than the To date on screen. */
function CutoffNote({ data, dateTo }: { data: StaffKra; dateTo?: string }) {
  const later = Boolean(dateTo && data.cutoff_date && dateTo < data.cutoff_date);
  return (
    <Typography variant="body2" component="p" sx={{ m: 0 }}>
      Actuals calculated through <strong style={{ fontWeight: 600 }}>{formatBusinessDate(data.cutoff_date!)}</strong>{later && `, not only to the selected To date (${formatBusinessDate(dateTo!)})`}.
      {data.official?.cutoff_date && ` The official score covers through ${formatBusinessDate(data.official.cutoff_date)}.`}
    </Typography>
  );
}

function KraPanel({ id, range, open }: { id: number; range: ActivityFilters; open: () => void }) {
  const { data, error, isPending } = useKra(id, range);
  const measured = (data?.lines ?? []).filter((l) => l.achievement_pct !== null).sort((a, b) => b.weight - a.weight).slice(0, 5);
  return (
    <Panel title={data ? `KRA, ${monthName(data.month)}` : "KRA"} action={<Button size="small" sx={panelButton} onClick={open}>Open KRA</Button>}>
      {isPending && <Stack spacing={1} sx={{ p: 2 }}>{[0, 1, 2].map((i) => <Skeleton key={i} height={26} />)}</Stack>}
      {error && <Quiet icon={CircleAlert}>The KRA could not be loaded. Open the KRA tab to try again.</Quiet>}
      {data && measured.length === 0 && <Quiet icon={Target}>{data.plan ? "No KPI has a measured result yet this month." : data.plan_reason}</Quiet>}
      {data && measured.length > 0 && <Box sx={{ px: 2, py: 1, borderBottom: 1, borderColor: "divider" }}><CutoffNote data={data} dateTo={range.date_to} /></Box>}
      {data && measured.map((l) => (
        <Stack key={l.code} direction="row" sx={{ alignItems: "center", justifyContent: "space-between", gap: 2, px: 2, py: 1.25, "& + &": { borderTop: 1, borderColor: "divider" } }}>
          <Box sx={{ minWidth: 0 }}><Typography variant="body2" sx={{ fontWeight: 500 }}>{l.name}</Typography>{small(`${amount(l.actual, l.unit)} of ${amount(l.target_to_date ?? l.target, l.unit)}`)}</Box>
          <Box sx={{ width: 110, flexShrink: 0 }}><Achievement line={l} provisional={data.provisional} /></Box>
        </Stack>
      ))}
    </Panel>
  );
}

function dayColumns(data: StaffDetail, today: string): ActivityColumn<StaffDay>[] {
  return [
    { key: "date", header: "Date", render: (d) => <Box component="span" sx={{ fontWeight: 600, whiteSpace: "nowrap" }}>{formatBusinessDate(d.date)}</Box> },
    { key: "login", header: "First login", render: (d) => (d.first_login_at ? formatTimeIST(d.first_login_at) : dash) },
    { key: "duties", header: "Duties", width: 140, render: (d) => <TargetCell label="Duties" actual={d.duties_completed} target={d.duties_expected || null} note="None scheduled" over={d.date < today} /> },
    ...data.kpis.filter((k) => !k.now).map((k): ActivityColumn<StaffDay> => ({ key: k.key, header: k.label, align: "right", render: (d) => d.actions[k.key] ?? 0 })),
  ];
}

/** Every role except RM, whose own summary stays as it is. */
export function StaffSummaryTab({ data, range, today, open }: { data: StaffDetail; range: ActivityFilters; today: string; open: (tab: string) => void }) {
  const [page, setPage] = useState(0);
  const { duties, pending } = data;
  const work = data.kpis.filter((k) => !k.now).map(toCard);
  const position: Kpi[] = [
    ...data.kpis.filter((k) => k.now).map(toCard),
    { label: "Pending items", now: true, icon: Clock, value: pending.open, tone: "neutral" },
    { label: "Overdue items", now: true, icon: CircleAlert, value: pending.overdue, tone: pending.overdue ? "error" : "success" },
  ];
  const duty: Kpi = { label: "Duties completed", icon: ListChecks, value: duties.completed, target: duties.expected || null, over: data.date_to < today,
    hint: duties.expected ? (duties.completed_late ? `${duties.completed_late} completed late` : undefined) : "None scheduled in these dates" };
  return (
    <Stack spacing={2.5}>
      <KpiGrid label="Work in these dates" items={work.length ? [duty, ...work] : [duty, ...position]} />
      {work.length > 0 && <KpiGrid label="Position now" items={position} />}
      <Box sx={{ display: "grid", gap: 2, gridTemplateColumns: { xs: "minmax(0, 1fr)", md: "repeat(2, minmax(0, 1fr))" }, alignItems: "start" }}>
        <Attention data={data} open={() => open("pending")} />
        <KraPanel id={data.employee.id} range={range} open={() => open("kra")} />
      </Box>
      <Typography component="h2" sx={{ fontWeight: 600, fontSize: "1.0625rem" }}>Daily activity</Typography>
      <ActivityTable caption="Daily activity" columns={dayColumns(data, today)} rows={data.daily.slice(page * 31, page * 31 + 31)} getRowId={(d) => d.date} loading={false}
        total={data.daily.length} page={page} pageSize={31} onPageChange={setPage} emptyTitle="No dates in this range" />
      {data.data_notes.map((note) => <Typography key={note} variant="caption" color="text.secondary" component="p" sx={{ m: 0 }}>{note}</Typography>)}
    </Stack>
  );
}

// --- KRA ------------------------------------------------------------------------------------------

const kraColumns = (provisional: boolean, official: boolean): ActivityColumn<KraLine>[] => [
  { key: "kpi", header: "KPI", render: (l) => <Box sx={{ minWidth: { sm: 180 } }}><Box component="span" sx={{ fontWeight: 600 }}>{l.name}</Box>{small(l.code)}</Box> },
  { key: "weight", header: "Weight", align: "right", render: (l) => figure.format(l.weight) },
  { key: "target", header: "Target", render: (l) => (
    <Stack sx={{ alignItems: "flex-start", gap: 0.5 }}>
      {l.target === null ? dash : <Box component="span" sx={{ whiteSpace: "nowrap" }}>{l.lower_is_better && "At most "}{amount(l.target, l.unit)}</Box>}
      {l.target !== null && small(l.basis)}
      {l.target_source === "OVERRIDE" && <><Pill tone="info">Approved override</Pill>{l.override_from && small(`From ${formatBusinessDate(l.override_from)}${l.override_to ? ` to ${formatBusinessDate(l.override_to)}` : ""}`)}</>}
    </Stack>
  ) },
  { key: "due", header: "Target to date", align: "right", render: (l) => amount(l.target_to_date, l.unit) },
  { key: "actual", header: "Actual", align: "right", render: (l) => amount(l.actual, l.unit) },
  { key: "pct", header: "Achievement", width: 130, render: (l) => <Achievement line={l} provisional={provisional} /> },
  ...(official ? [{ key: "points", header: "Official points", align: "right" as const, render: (l: KraLine) => amount(l.official_points, "") }] : []),
  { key: "source", header: "Measured by", render: (l) => <Box sx={{ minWidth: { sm: 150 }, maxWidth: 280 }}>{l.measured_by}{l.reason && small(l.reason)}</Box> },
];

export function KraTab({ id, range }: { id: number; range: ActivityFilters }) {
  const { data, error, isPending, isPlaceholderData, refetch } = useKra(id, range);
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} what="the KRA" />;
  const official = data?.official;
  return (
    <Stack spacing={1.5}>
      <Stack direction="row" sx={{ gap: 1, rowGap: 0.75, flexWrap: "wrap", alignItems: "center" }}>
        <Typography component="h2" sx={{ fontWeight: 600, fontSize: "1.0625rem" }}>{data ? `KRA, ${monthName(data.month)}` : "KRA"}</Typography>
        {data?.plan && <Pill>{data.plan}</Pill>}
        {data?.plan && data.provisional && <Pill tone="info" icon={Clock}>Month in progress</Pill>}
        {official && <Pill tone="success" icon={CircleCheck}>Official: {official.status}{official.final_total !== null && `, ${figure.format(official.final_total)}${official.maximum !== null ? ` of ${figure.format(official.maximum)}` : ""}`}{official.band && ` (${official.band})`}</Pill>}
      </Stack>
      {data?.cutoff_date && <CutoffNote data={data} dateTo={range.date_to} />}
      <Typography variant="caption" color="text.secondary">The KRA month is the month of the To date. Targets come from the active KRA plan, or from this employee's approved override.</Typography>
      <ActivityTable caption="KRA" columns={kraColumns(data?.provisional ?? true, Boolean(official))} rows={data?.lines ?? []} getRowId={(l) => l.code} loading={isPending} updating={isPlaceholderData}
        emptyIcon={Target} emptyTitle="No KRA to show" emptyHint={data?.plan_reason} />
    </Stack>
  );
}
