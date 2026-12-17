/** P3/P4 (27 Oct 2026): My Schedule - the RM's own appointments and scheduled IAP sessions in one
 * calendar (IST). Booking, rescheduling, cancelling and completing go to the server, which
 * checks ownership, times and overlaps; a booking never counts for any KPI. */
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Stack, Tab, Tabs, TextField, ToggleButton, ToggleButtonGroup, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { clientsApi, myLeadsApi, scheduleApi } from "../../api/endpoints";
import type { MeetingModeCode, ScheduleEvent } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { formatBusinessDate } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { StatusChip } from "../../components/StatusChip";
import { SummaryTiles } from "../../components/SummaryTiles";
import { DURATIONS, MODE_LABEL, SCHEDULE_KEY, STATUS_LABEL, STATUS_TONE, durationMinutes, endIso, istDate, istTime, monthCells, monthRange, shiftMonth, toIstIso } from "./scheduleTime";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function who(e: ScheduleEvent): string {
  if (e.kind === "IAP") return `IAP · ${e.iap?.company ?? ""}`;
  if (e.client) return `${e.client.code} ${e.client.name}`;
  return e.lead ? `Lead · ${e.lead.name}` : "";
}

export function MySchedulePage() {
  const today = istDate(new Date());
  const [view, setView] = useState<"calendar" | "list">("calendar");
  const [month, setMonth] = useState(shiftMonth(today, 0));
  const [kind, setKind] = useState<"ALL" | "APPOINTMENT" | "IAP">("ALL");
  const [status, setStatus] = useState("SCHEDULED");
  const [booking, setBooking] = useState(false);
  const [open, setOpen] = useState<ScheduleEvent | null>(null);
  const range = monthRange(month);
  const feed = useQuery({ queryKey: [...SCHEDULE_KEY, range.from, range.to], queryFn: () => scheduleApi.feed(range.from, range.to) });
  const events = (feed.data ?? []).filter((e) => (kind === "ALL" || e.kind === kind) && (status === "ALL" || e.status === status));
  const monthLabel = new Intl.DateTimeFormat("en-IN", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${month}T12:00:00Z`));
  // P7 (design review): summary figures for the days around today, whatever month is shown.
  const lookBack = istDate(new Date(Date.now() - 30 * 86_400_000));
  const weekEnd = istDate(new Date(Date.now() + 6 * 86_400_000));
  const around = useQuery({ queryKey: [...SCHEDULE_KEY, "summary", lookBack, weekEnd], queryFn: () => scheduleApi.feed(lookBack, weekEnd) });
  const stillScheduled = (around.data ?? []).filter((e) => e.status === "SCHEDULED");
  const summary = around.data ? {
    today: stillScheduled.filter((e) => istDate(e.starts_at) === today).length,
    week: stillScheduled.filter((e) => new Date(e.ends_at).getTime() > Date.now()).length,
    waiting: stillScheduled.filter((e) => new Date(e.ends_at).getTime() <= Date.now()).length,
  } : undefined;

  const columns: Column<ScheduleEvent>[] = [
    { key: "date", header: "Date", render: (e) => formatBusinessDate(istDate(e.starts_at)) },
    { key: "time", header: "Time (IST)", render: (e) => `${istTime(e.starts_at)}–${istTime(e.ends_at)}` },
    { key: "what", header: "What", render: (e) => <>{e.kind === "IAP" && <Chip size="small" label="IAP" sx={{ mr: 0.5 }} />}{e.title}</> },
    { key: "with", header: "With", render: who },
    { key: "mode", header: "Mode", render: (e) => MODE_LABEL[e.mode] ?? e.mode },
    { key: "status", header: "Status", render: (e) => <StatusChip label={STATUS_LABEL[e.status] ?? e.status} tone={STATUS_TONE[e.status]} /> },
    { key: "open", header: "", render: (e) => <Button size="small" onClick={() => setOpen(e)}>Open</Button> },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow={`Relationship management · ${formatBusinessDate(today)}`} title="My schedule"
        subtitle="Your appointments and scheduled IAP sessions (times in IST). Bookings do not count for any KPI: log the meeting or file the IAP session once it has taken place."
        actions={<Button variant="contained" onClick={() => setBooking(true)}>Book appointment</Button>} />
      {around.isError ? <ApiErrorAlert error={around.error} /> : (
        <SummaryTiles label="Schedule summary" tiles={[
          { label: "Today", value: summary?.today, hint: "Still scheduled" },
          { label: "Next 7 days", value: summary?.week, hint: "Upcoming bookings" },
          { label: "Waiting for an update", value: summary?.waiting, attention: true, hint: "Past bookings to mark done, cancel or record (last 30 days)" },
        ]} />
      )}
      <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ alignItems: { md: "center" } }}>
        <Tabs value={view} onChange={(_e, v) => setView(v)} aria-label="Schedule view">
          <Tab value="calendar" label="Calendar" />
          <Tab value="list" label="List" />
        </Tabs>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Button size="small" onClick={() => setMonth(shiftMonth(month, -1))} aria-label="Previous month">‹</Button>
          <Typography sx={{ minWidth: 140, textAlign: "center" }} aria-live="polite">{monthLabel}</Typography>
          <Button size="small" onClick={() => setMonth(shiftMonth(month, 1))} aria-label="Next month">›</Button>
          <Button size="small" onClick={() => setMonth(shiftMonth(today, 0))}>Today</Button>
        </Stack>
        <TextField select size="small" label="Type" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)} sx={{ minWidth: 150 }}>
          <MenuItem value="ALL">Everything</MenuItem>
          <MenuItem value="APPOINTMENT">Appointments</MenuItem>
          <MenuItem value="IAP">IAP sessions</MenuItem>
        </TextField>
        <TextField select size="small" label="Status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ minWidth: 150 }}>
          <MenuItem value="SCHEDULED">Scheduled</MenuItem>
          <MenuItem value="COMPLETED">Completed</MenuItem>
          <MenuItem value="FILED">IAP held and filed</MenuItem>
          <MenuItem value="CANCELLED">Cancelled</MenuItem>
          <MenuItem value="ALL">All</MenuItem>
        </TextField>
      </Stack>
      <ApiErrorAlert error={feed.error} />
      {!feed.isLoading && !feed.isError && events.length === 0 && (
        <Alert severity="info">Nothing in {monthLabel} for these filters. Use “Book appointment”, or schedule an IAP session from the IAPs page.</Alert>
      )}
      {view === "calendar" ? <MonthGrid month={month} events={events} today={today} onOpen={setOpen} /> : (
        <DataTable caption="My schedule" columns={columns} rows={events} getRowId={(e) => `${e.kind}-${e.id}`} loading={feed.isFetching}
          total={events.length} page={0} onPageChange={() => undefined} emptyMessage="Nothing scheduled." />
      )}
      {booking && <BookDialog onClose={() => setBooking(false)} />}
      {open && <EventDialog event={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}

function MonthGrid({ month, events, today, onOpen }: { month: string; events: ScheduleEvent[]; today: string; onOpen: (e: ScheduleEvent) => void }) {
  const byDay = new Map<string, ScheduleEvent[]>();
  for (const e of events) byDay.set(istDate(e.starts_at), [...(byDay.get(istDate(e.starts_at)) ?? []), e]);
  return (
    <Box role="grid" aria-label="Month calendar" sx={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", gap: 0.5 }}>
      {WEEKDAYS.map((d) => <Typography key={d} role="columnheader" variant="caption" sx={{ textAlign: "center", fontWeight: 600 }}>{d}</Typography>)}
      {monthCells(month).map((day, i) => (
        <Paper key={day ?? `pad-${i}`} variant="outlined" role="gridcell" aria-label={day ?? undefined}
          sx={{ minHeight: 88, p: 0.5, bgcolor: day === today ? "action.selected" : undefined, opacity: day ? 1 : 0.4, overflow: "hidden" }}>
          {day && <Typography variant="caption" sx={{ fontWeight: day === today ? 700 : 400 }}>{Number(day.slice(8))}</Typography>}
          <Stack spacing={0.25}>
            {(day ? byDay.get(day) ?? [] : []).map((e) => (
              <Chip key={`${e.kind}-${e.id}`} size="small" clickable onClick={() => onOpen(e)} color={e.kind === "IAP" ? "secondary" : "primary"}
                variant={e.status === "SCHEDULED" ? "filled" : "outlined"} label={`${istTime(e.starts_at)} ${e.title}`}
                sx={{ justifyContent: "flex-start", maxWidth: "100%" }} />
            ))}
          </Stack>
        </Paper>
      ))}
    </Box>
  );
}

function BookDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [party, setParty] = useState<"client" | "lead">("client");
  const [form, setForm] = useState({ client: "", lead: "", date: istDate(new Date()), time: "10:00", minutes: 60, purpose: "", mode: "IN_PERSON" as MeetingModeCode, location: "", notes: "" });
  const clients = useQuery({ queryKey: ["schedule-clients"], queryFn: () => clientsApi.list({ is_active: "true" }) });
  const leads = useQuery({ queryKey: ["schedule-leads"], queryFn: () => myLeadsApi.list(1) });
  const book = useMutation({
    mutationFn: () => scheduleApi.book({
      ...(party === "client" ? { client: Number(form.client) } : { lead: Number(form.lead) }),
      starts_at: toIstIso(form.date, form.time), ends_at: endIso(form.date, form.time, form.minutes),
      purpose: form.purpose, mode: form.mode, location: form.location, notes: form.notes,
    }),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: SCHEDULE_KEY }); onClose(); },
  });
  const set = (patch: Partial<typeof form>) => { book.reset(); setForm({ ...form, ...patch }); };
  const ready = (party === "client" ? !!form.client : !!form.lead) && !!form.date && !!form.time && !!form.purpose.trim();
  const generalError = book.error instanceof ApiError && Object.keys(book.error.fields ?? {}).length > 0 ? null : book.error;
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="book-title">
      <DialogTitle id="book-title">Book appointment</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <ToggleButtonGroup exclusive size="small" value={party} onChange={(_e, v) => v && setParty(v)} aria-label="Appointment with">
          <ToggleButton value="client">Client</ToggleButton>
          <ToggleButton value="lead">Lead</ToggleButton>
        </ToggleButtonGroup>
        {party === "client" ? (
          <TextField select label="Client" required value={form.client} onChange={(e) => set({ client: e.target.value })}
            error={!!fieldErr(book.error, "client")} helperText={fieldErr(book.error, "client")}>
            {(clients.data?.results ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.client_code} {c.name}</MenuItem>)}
          </TextField>
        ) : (
          <TextField select label="Lead" required value={form.lead} onChange={(e) => set({ lead: e.target.value })}
            error={!!fieldErr(book.error, "lead")} helperText={fieldErr(book.error, "lead")}>
            {(leads.data?.results ?? []).map((l) => <MenuItem key={l.id} value={String(l.id)}>{l.name}</MenuItem>)}
          </TextField>
        )}
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
          <TextField type="date" label="Date" required value={form.date} onChange={(e) => set({ date: e.target.value })} slotProps={{ inputLabel: { shrink: true } }}
            error={!!fieldErr(book.error, "starts_at")} helperText={fieldErr(book.error, "starts_at")} />
          <TextField type="time" label="Start (IST)" required value={form.time} onChange={(e) => set({ time: e.target.value })} slotProps={{ inputLabel: { shrink: true } }} />
          <TextField select label="Duration" value={form.minutes} onChange={(e) => set({ minutes: Number(e.target.value) })}
            error={!!fieldErr(book.error, "ends_at")} helperText={fieldErr(book.error, "ends_at")}>
            {DURATIONS.map((m) => <MenuItem key={m} value={m}>{m < 60 ? `${m} min` : `${m / 60} h`}</MenuItem>)}
          </TextField>
        </Stack>
        <TextField label="Purpose" required value={form.purpose} onChange={(e) => set({ purpose: e.target.value })}
          error={!!fieldErr(book.error, "purpose")} helperText={fieldErr(book.error, "purpose")} />
        <TextField select label="Mode" value={form.mode} onChange={(e) => set({ mode: e.target.value as MeetingModeCode })}>
          {Object.entries(MODE_LABEL).map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
        </TextField>
        <TextField label="Location / link" value={form.location} onChange={(e) => set({ location: e.target.value })} />
        <TextField label="Notes" multiline minRows={2} value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
        <ApiErrorAlert error={generalError} />
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!ready || book.isPending} onClick={() => book.mutate()}>Book</Button>
      </DialogActions>
    </Dialog>
  );
}

export function EventDialog({ event, onClose }: { event: ScheduleEvent; onClose: () => void }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<"view" | "reschedule" | "cancel">("view");
  const [date, setDate] = useState(istDate(event.starts_at));
  const [time, setTime] = useState(istTime(event.starts_at));
  const [minutes, setMinutes] = useState(durationMinutes(event.starts_at, event.ends_at));
  const [reason, setReason] = useState("");
  const isIap = event.kind === "IAP";
  const done = async () => { await qc.invalidateQueries({ queryKey: SCHEDULE_KEY }); await qc.invalidateQueries({ queryKey: ["iap-scheduled"] }); onClose(); };
  const act = useMutation({
    mutationFn: (): Promise<unknown> => {
      const start = toIstIso(date, time);
      const end = endIso(date, time, minutes);
      if (mode === "reschedule") return isIap ? scheduleApi.rescheduleIap(event.id, event.version, start, end) : scheduleApi.reschedule(event.id, event.version, start, end);
      if (mode === "cancel") return isIap ? scheduleApi.cancelIap(event.id, event.version, reason) : scheduleApi.cancel(event.id, event.version, reason);
      return scheduleApi.complete(event.id, event.version);
    },
    onSuccess: done,
  });
  const scheduled = event.status === "SCHEDULED";
  const future = new Date(event.starts_at).getTime() > Date.now();
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="event-title">
      <DialogTitle id="event-title">{event.title}</DialogTitle>
      <DialogContent><Stack spacing={1.5} sx={{ pt: 1 }}>
        <Typography variant="body2">{formatBusinessDate(istDate(event.starts_at))}, {istTime(event.starts_at)}–{istTime(event.ends_at)} IST · {MODE_LABEL[event.mode] ?? event.mode}{event.location && ` · ${event.location}`}</Typography>
        <Typography variant="body2">Status: {STATUS_LABEL[event.status] ?? event.status}</Typography>
        <Stack direction="row" spacing={1}>
          {event.client && <Button size="small" component={RouterLink} to={`/clients/${event.client.id}`}>Open client {event.client.code}</Button>}
          {event.lead && <Button size="small" component={RouterLink} to={`/my-leads/${event.lead.id}`}>Open lead</Button>}
          {event.iap && <Button size="small" component={RouterLink} to="/crm/iaps">Open IAPs</Button>}
        </Stack>
        {isIap && scheduled && <Alert severity="info" variant="outlined">When the session has taken place, use “Record completed session” on the IAPs page (Scheduled IAPs) to file the attendance and evidence for HR.</Alert>}
        {mode === "reschedule" && (
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField type="date" label="New date" value={date} onChange={(e) => { act.reset(); setDate(e.target.value); }} slotProps={{ inputLabel: { shrink: true } }}
              error={!!fieldErr(act.error, "starts_at")} helperText={fieldErr(act.error, "starts_at")} />
            <TextField type="time" label="New start (IST)" value={time} onChange={(e) => { act.reset(); setTime(e.target.value); }} slotProps={{ inputLabel: { shrink: true } }} />
            <TextField select label="Duration" value={minutes} onChange={(e) => { act.reset(); setMinutes(Number(e.target.value)); }}
              error={!!fieldErr(act.error, "ends_at")} helperText={fieldErr(act.error, "ends_at")}>
              {[...new Set([...DURATIONS, minutes])].sort((a, b) => a - b).map((m) => <MenuItem key={m} value={m}>{m < 60 ? `${m} min` : `${m / 60} h`}</MenuItem>)}
            </TextField>
          </Stack>
        )}
        {mode === "cancel" && (
          <TextField label="Reason for cancelling" required value={reason} onChange={(e) => { act.reset(); setReason(e.target.value); }}
            error={!!fieldErr(act.error, "reason")} helperText={fieldErr(act.error, "reason")} />
        )}
        <ApiErrorAlert error={act.error instanceof ApiError && Object.keys(act.error.fields ?? {}).length > 0 ? null : act.error} />
      </Stack></DialogContent>
      <DialogActions>
        {mode === "view" && scheduled && future && <Button onClick={() => setMode("reschedule")}>Reschedule</Button>}
        {mode === "view" && scheduled && (isIap || future) && <Button color="warning" onClick={() => setMode("cancel")}>Cancel booking</Button>}
        {mode === "view" && scheduled && !isIap && !future && <Button onClick={() => act.mutate()} disabled={act.isPending}>Mark completed</Button>}
        {mode !== "view" && <Button onClick={() => { act.reset(); setMode("view"); }}>Back</Button>}
        {mode === "reschedule" && <Button variant="contained" disabled={act.isPending} onClick={() => act.mutate()}>Save new time</Button>}
        {mode === "cancel" && <Button variant="contained" color="warning" disabled={act.isPending || !reason.trim()} onClick={() => act.mutate()}>Cancel booking</Button>}
        {mode === "view" && <Button onClick={onClose}>Close</Button>}
      </DialogActions>
    </Dialog>
  );
}
