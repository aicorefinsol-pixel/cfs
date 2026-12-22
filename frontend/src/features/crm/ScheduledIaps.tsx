/** P4 (27 Oct 2026), changed Dec 2026: scheduled IAP sessions. Planning a session is separate from
 * submitting it: once the session has taken place the RM submits the signed attendance sheet to
 * Digital Marketing (the only normal route; the older "record with text references" action was
 * retired from this screen, its API stays for history). A plan alone never counts for R12. */
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { scheduleApi } from "../../api/endpoints";
import type { IapRow, IapScheduled, MeetingModeCode, ScheduleEvent } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { formatBusinessDate } from "../../components/DateTimeText";
import { StatusChip } from "../../components/StatusChip";
import { SummaryTiles } from "../../components/SummaryTiles";
import { EventDialog } from "../schedule/MySchedulePage";
import { DURATIONS, MODE_LABEL, SCHEDULE_KEY, STATUS_LABEL, STATUS_TONE, endIso, istDate, istTime, toIstIso } from "../schedule/scheduleTime";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);
const onlyGeneral = (e: unknown) => (e instanceof ApiError && Object.keys(e.fields ?? {}).length > 0 ? null : e);
const KEY = ["iap-scheduled"];

const asEvent = (s: IapScheduled): ScheduleEvent => ({
  kind: "IAP", id: s.id, title: s.topic || `IAP at ${s.company}`, starts_at: s.starts_at, ends_at: s.ends_at, status: s.status, mode: s.mode,
  location: s.venue, client: null, lead: null, iap: { id: s.iap, company: s.company, filed_session: s.filed_session }, version: s.version });

export function ScheduleIapDialog({ iap, onClose }: { iap: IapRow; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ date: istDate(new Date()), time: "11:00", minutes: 120, topic: "", venue: "", mode: "IN_PERSON" as MeetingModeCode, expected: "", notes: "" });
  const save = useMutation({
    mutationFn: () => scheduleApi.scheduleIap(iap.id, {
      starts_at: toIstIso(form.date, form.time), ends_at: endIso(form.date, form.time, form.minutes), topic: form.topic, venue: form.venue,
      mode: form.mode, expected_attendees: form.expected ? Number(form.expected) : null, notes: form.notes }),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: KEY }); await qc.invalidateQueries({ queryKey: SCHEDULE_KEY }); onClose(); },
  });
  const set = (patch: Partial<typeof form>) => { save.reset(); setForm({ ...form, ...patch }); };
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="sched-iap-title">
      <DialogTitle id="sched-iap-title">Schedule an IAP session at {iap.company}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
          <TextField type="date" label="Date" required value={form.date} onChange={(e) => set({ date: e.target.value })} slotProps={{ inputLabel: { shrink: true } }}
            error={!!fieldErr(save.error, "starts_at")} helperText={fieldErr(save.error, "starts_at")} />
          <TextField type="time" label="Start (IST)" required value={form.time} onChange={(e) => set({ time: e.target.value })} slotProps={{ inputLabel: { shrink: true } }} />
          <TextField select label="Duration" value={form.minutes} onChange={(e) => set({ minutes: Number(e.target.value) })}
            error={!!fieldErr(save.error, "ends_at")} helperText={fieldErr(save.error, "ends_at")}>
            {DURATIONS.map((m) => <MenuItem key={m} value={m}>{m < 60 ? `${m} min` : `${m / 60} h`}</MenuItem>)}
          </TextField>
        </Stack>
        <TextField label="Topic" value={form.topic} onChange={(e) => set({ topic: e.target.value })} />
        <TextField label="Venue / link" value={form.venue} onChange={(e) => set({ venue: e.target.value })} />
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
          <TextField select label="Mode" value={form.mode} onChange={(e) => set({ mode: e.target.value as MeetingModeCode })} sx={{ minWidth: 160 }}>
            {Object.entries(MODE_LABEL).map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
          </TextField>
          <TextField label="Expected attendees" value={form.expected} onChange={(e) => set({ expected: e.target.value.replace(/\D/g, "") })} slotProps={{ htmlInput: { inputMode: "numeric" } }} />
        </Stack>
        <TextField label="Notes" multiline minRows={2} value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
        <Typography variant="body2" color="text.secondary">A scheduled session does not count for the IAP KPI. After it takes place, submit the signed attendance sheet to Digital Marketing; the session is then filed for the IAP KPI.</Typography>
        <ApiErrorAlert error={onlyGeneral(save.error)} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button><Button variant="contained" disabled={save.isPending || !form.date || !form.time} onClick={() => save.mutate()}>Schedule</Button></DialogActions>
    </Dialog>
  );
}

/** Dec 2026: HR-IAP-style handover. The RM attaches the real signed attendance sheet and submits
 * it to Digital Marketing; the session is filed and its R12 result is shown straight away. */
function HandoverDialog({ plan, onClose }: { plan: IapScheduled; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ held_on: istDate(plan.starts_at), attendee_count: plan.expected_attendees != null ? String(plan.expected_attendees) : "", notes: "" });
  const [file, setFile] = useState<File | null>(null);
  const [done, setDone] = useState<IapScheduled | null>(null);
  const save = useMutation({
    mutationFn: (confirmDistinct: boolean) => scheduleApi.submitHandover(plan.id, { version: plan.version, held_on: form.held_on,
      attendee_count: Number(form.attendee_count), file: file as File, notes: form.notes, ...(confirmDistinct ? { confirm_distinct: true } : {}) }),
    onSuccess: async (row) => {
      await qc.invalidateQueries({ queryKey: KEY }); await qc.invalidateQueries({ queryKey: SCHEDULE_KEY }); await qc.invalidateQueries({ queryKey: ["crm-iaps"] });
      setDone(row);
    },
  });
  const set = (patch: Partial<typeof form>) => { save.reset(); setForm({ ...form, ...patch }); };
  const ready = !!form.held_on && /^\d+$/.test(form.attendee_count) && file !== null;
  const err = save.error instanceof ApiError ? save.error : null;
  const sameDay = err?.code === "iap_same_day_session_filed";
  const result = done?.handover;
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="handover-iap-title">
      <DialogTitle id="handover-iap-title">Submit the attendance sheet for {plan.company}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        {result ? <HandoverResult handover={result} /> : (<>
          <Alert severity="info" variant="outlined">Attach the signed attendance sheet of the session that took place. It goes to Digital Marketing and the session is filed for your IAP KPI (R12) immediately.</Alert>
          <TextField type="date" label="Held on" required value={form.held_on} onChange={(e) => set({ held_on: e.target.value })} slotProps={{ inputLabel: { shrink: true } }}
            error={!!fieldErr(save.error, "held_on")} helperText={fieldErr(save.error, "held_on")} />
          <TextField label="Actual attendees" required value={form.attendee_count} onChange={(e) => set({ attendee_count: e.target.value.replace(/\D/g, "") })}
            error={!!fieldErr(save.error, "attendee_count")} helperText={fieldErr(save.error, "attendee_count")} slotProps={{ htmlInput: { inputMode: "numeric" } }} />
          <Stack spacing={0.5}>
            <Button component="label" variant="outlined" aria-label="Attendance sheet file">
              {file ? file.name : "Choose attendance sheet (PDF, PNG or JPG)"}
              <input hidden type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" aria-label="Attendance sheet"
                onChange={(e) => { save.reset(); setFile(e.target.files?.[0] ?? null); }} />
            </Button>
            {fieldErr(save.error, "file") && <Typography variant="caption" color="error">{fieldErr(save.error, "file")}</Typography>}
          </Stack>
          <TextField label="Notes" multiline value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
          {sameDay && <Alert severity="warning" action={<Button size="small" disabled={save.isPending} onClick={() => save.mutate(true)}>It was a different session – submit</Button>}>{err?.message}</Alert>}
          <ApiErrorAlert error={sameDay ? null : onlyGeneral(save.error)} />
        </>)}
      </Stack></DialogContent>
      <DialogActions>
        {result ? <Button onClick={onClose}>Close</Button> : (<><Button onClick={onClose}>Cancel</Button>
          <Button variant="contained" disabled={!ready || save.isPending} onClick={() => save.mutate(false)}>Submit to Digital Marketing</Button></>)}
      </DialogActions>
    </Dialog>
  );
}

function HandoverResult({ handover }: { handover: NonNullable<IapScheduled["handover"]> }) {
  const snap = handover.r12_snapshot ?? {};
  return (
    <Stack spacing={1} aria-label="Handover result">
      <Alert severity={handover.r12_counts ? "success" : "warning"}>
        {handover.r12_counts ? "Submitted. This session counts for R12." : `Submitted. No R12 credit: ${handover.r12_reason}`}
      </Alert>
      {handover.r12_counts && snap.available && (
        <Typography variant="body2">R12 for {snap.month}: {snap.actual} session(s), {snap.points} points of {snap.weight}.</Typography>
      )}
      {handover.r12_counts && <Typography variant="body2" color="text.secondary">Provisional until the monthly KRA is finalised.</Typography>}
      {handover.r12_counts && !snap.available && <Typography variant="body2" color="text.secondary">{snap.reason ?? "Your KRA preview will show the points."}</Typography>}
    </Stack>
  );
}

const STATUS_TABS = [["SCHEDULED", "Scheduled"], ["FILED", "Held and filed"], ["CANCELLED", "Cancelled"], ["ALL", "All"]] as const;

export function ScheduledIapsPanel() {
  const [status, setStatus] = useState("SCHEDULED");
  const [opened, setOpened] = useState<IapScheduled | null>(null);
  const [handing, setHanding] = useState<IapScheduled | null>(null);
  // P7 (design review): one request for the RM's own plans; the status tabs, their counts and the
  // summary figures are counted from it.
  const list = useQuery({ queryKey: [...KEY, "ALL"], queryFn: () => scheduleApi.iapScheduled(undefined) });
  const started = (s: IapScheduled) => new Date(s.starts_at).getTime() <= Date.now();
  const all = list.data;
  const count = (code: string) => (all ? all.filter((s) => code === "ALL" || s.status === code).length : undefined);
  const rows = (all ?? []).filter((s) => status === "ALL" || s.status === status);
  const columns: Column<IapScheduled>[] = [
    { key: "when", header: "When (IST)", render: (s) => `${formatBusinessDate(istDate(s.starts_at))} ${istTime(s.starts_at)}–${istTime(s.ends_at)}` },
    { key: "iap", header: "IAP", render: (s) => s.company },
    { key: "topic", header: "Topic", render: (s) => s.topic || "—" },
    { key: "expected", header: "Expected", render: (s) => s.expected_attendees ?? "—" },
    { key: "status", header: "Status", render: (s) => s.status === "SCHEDULED" && started(s)
      ? <StatusChip label="Ready to submit" tone="warning" /> : <StatusChip label={STATUS_LABEL[s.status] ?? s.status} tone={STATUS_TONE[s.status]} /> },
    { key: "dm", header: "Digital Marketing", render: (s) => s.handover
      ? <StatusChip label={s.handover.r12_counts ? "Submitted · R12 counted" : "Submitted · no R12 credit"} tone={s.handover.r12_counts ? "success" : "warning"} />
      : s.dm_task ? `Pamphlet task ${s.dm_task.reference}` : s.status === "SCHEDULED" ? "Task pending set-up" : "—" },
    { key: "actions", header: "", render: (s) => s.handover ? (
      <Button size="small" component="a" href={s.handover.download_url} aria-label={`Download attendance sheet ${s.handover.original_filename}`}>Attendance sheet</Button>
    ) : s.status !== "SCHEDULED" ? null : (
      <Stack direction="row" spacing={0.5}>
        <Button size="small" onClick={() => setOpened(s)}>Reschedule / cancel</Button>
        <Button size="small" variant="contained" disabled={!started(s)} title={started(s) ? undefined : "Available once the session has started"} onClick={() => setHanding(s)}>Submit attendance sheet</Button>
      </Stack>) },
  ];
  return (
    <Stack spacing={2}>
      {!list.isError && (
        <SummaryTiles label="Scheduled IAP summary" tiles={[
          { label: "Upcoming", value: all?.filter((s) => s.status === "SCHEDULED" && !started(s)).length },
          { label: "Ready to submit", value: all?.filter((s) => s.status === "SCHEDULED" && started(s)).length, attention: true,
            hint: "Started; submit the attendance sheet" },
          { label: "Held and filed", value: count("FILED"), hint: "Counted for R12 only through the filed session" },
          { label: "Cancelled", value: count("CANCELLED") },
        ]} />
      )}
      <Tabs value={status} onChange={(_e, v) => setStatus(v)} aria-label="Scheduled IAP status" variant="scrollable" allowScrollButtonsMobile>
        {STATUS_TABS.map(([code, label]) => <Tab key={code} value={code} label={count(code) === undefined ? label : `${label} (${count(code)})`} />)}
      </Tabs>
      <ApiErrorAlert error={list.error} />
      <DataTable caption="Scheduled IAP sessions" columns={columns} rows={rows} getRowId={(s) => s.id} loading={list.isFetching}
        total={rows.length} page={0} onPageChange={() => undefined} emptyMessage="No scheduled IAP sessions. Use “Schedule session” on an IAP." />
      {handing && <HandoverDialog plan={handing} onClose={() => setHanding(null)} />}
      {opened && <EventDialog event={asEvent(opened)} onClose={() => setOpened(null)} />}
    </Stack>
  );
}
