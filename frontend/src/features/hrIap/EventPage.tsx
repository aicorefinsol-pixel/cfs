import {
  Alert, Box, Button, Chip, Link, MenuItem, Paper, Stack, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hrIapApi } from "./api";
import { EVIDENCE_LABEL, STATUS_LABEL, type IapEvent } from "./types";

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <Stack direction="row" spacing={2}>
      <Typography sx={{ width: 220 }} color="text.secondary">{label}</Typography>
      <Typography>{value ?? "—"}</Typography>
    </Stack>
  );
}

function errorsOf(error: unknown): Record<string, string[]> {
  return error instanceof ApiError ? error.fields : {};
}

function ConfirmSection({ event, refresh }: { event: IapEvent; refresh: () => void }) {
  const [date, setDate] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [venue, setVenue] = useState(event.venue);
  const [title, setTitle] = useState(event.title);
  const [expected, setExpected] = useState(event.expected_attendees?.toString() ?? "");
  const [mode, setMode] = useState("IN_PERSON");
  const confirm = useMutation({
    mutationFn: () => hrIapApi.confirmDate(event.id, {
      event_date: date, start_time: start, end_time: end, venue, title, mode,
      expected_attendees: expected || null, version: event.version,
    }),
    onSuccess: refresh,
  });
  const f = errorsOf(confirm.error);
  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="h3" component="h2">Confirm the event date</Typography>
        <Alert severity="info">
          Future dates are allowed. Confirming creates the Digital Marketing schedule entry and the pamphlet task straight away.
          The minimum attendees ({event.min_attendees_preview ?? "from the approved KRA"}) is recorded on the event at this moment.
        </Alert>
        <ApiErrorAlert error={confirm.error} />
        <TextField size="small" label="Topic" value={title} onChange={(e) => setTitle(e.target.value)} error={!!f.title} helperText={f.title?.[0]} />
        <TextField size="small" type="date" label="Event date" value={date} onChange={(e) => setDate(e.target.value)}
          slotProps={{ inputLabel: { shrink: true } }} error={!!f.event_date} helperText={f.event_date?.[0]} />
        <Stack direction="row" spacing={2}>
          <TextField size="small" type="time" label="Start time" value={start} onChange={(e) => setStart(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
          <TextField size="small" type="time" label="End time" value={end} onChange={(e) => setEnd(e.target.value)}
            slotProps={{ inputLabel: { shrink: true } }} error={!!f.end_time} helperText={f.end_time?.[0]} />
        </Stack>
        <TextField size="small" label="Venue" value={venue} onChange={(e) => setVenue(e.target.value)} error={!!f.venue} helperText={f.venue?.[0]} />
        <TextField size="small" select label="Mode" value={mode} onChange={(e) => setMode(e.target.value)}>
          <MenuItem value="IN_PERSON">In person</MenuItem><MenuItem value="ONLINE">Online</MenuItem><MenuItem value="HYBRID">Hybrid</MenuItem>
        </TextField>
        <TextField size="small" label="Expected attendees" value={expected} onChange={(e) => setExpected(e.target.value)} error={!!f.expected_attendees} helperText={f.expected_attendees?.[0]} />
        <Box><Button variant="contained" disabled={confirm.isPending} onClick={() => confirm.mutate()}>Confirm date</Button></Box>
      </Stack>
    </Paper>
  );
}

function SessionSection({ event, refresh }: { event: IapEvent; refresh: () => void }) {
  const [held, setHeld] = useState(true);
  const [date, setDate] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [count, setCount] = useState("");
  const [notes, setNotes] = useState("");
  const [cancel, setCancel] = useState("");
  const save = useMutation({
    mutationFn: () => hrIapApi.recordSession(event.id, {
      held, actual_date: date, actual_start: start, actual_end: end, attendees: count, notes, cancel_reason: cancel, version: event.version,
    }),
    onSuccess: refresh,
  });
  const f = errorsOf(save.error);
  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="h3" component="h2">Record session</Typography>
        <ApiErrorAlert error={save.error} />
        <TextField size="small" select label="Outcome" value={held ? "HELD" : "CANCELLED"} onChange={(e) => setHeld(e.target.value === "HELD")}>
          <MenuItem value="HELD">Event held</MenuItem><MenuItem value="CANCELLED">Cancelled</MenuItem>
        </TextField>
        {held ? (
          <>
            <TextField size="small" type="date" label="Actual date" value={date} onChange={(e) => setDate(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} error={!!f.actual_date} helperText={f.actual_date?.[0]} />
            <Stack direction="row" spacing={2}>
              <TextField size="small" type="time" label="Actual start" value={start} onChange={(e) => setStart(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
              <TextField size="small" type="time" label="Actual end" value={end} onChange={(e) => setEnd(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} error={!!f.end_time} helperText={f.end_time?.[0]} />
            </Stack>
            <TextField size="small" label="Actual attendees" value={count} onChange={(e) => setCount(e.target.value)} error={!!f.attendees} helperText={f.attendees?.[0] ?? `Applied minimum for this event: ${event.min_attendees_applied}`} />
            <TextField size="small" label="Notes" multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </>
        ) : (
          <TextField size="small" required label="Cancellation reason" value={cancel} onChange={(e) => setCancel(e.target.value)} error={!!f.cancel_reason} helperText={f.cancel_reason?.[0]} />
        )}
        <Box><Button variant="contained" disabled={save.isPending} onClick={() => save.mutate()}>Save session</Button></Box>
      </Stack>
    </Paper>
  );
}

function EvidenceSection({ event, refresh }: { event: IapEvent; refresh: () => void }) {
  const upload = useMutation({ mutationFn: (p: { kind: string; file: File }) => hrIapApi.uploadEvidence(event.id, p.kind, p.file), onSuccess: refresh });
  const submit = useMutation({ mutationFn: () => hrIapApi.submit(event.id, event.version), onSuccess: refresh });
  const held = event.status === "HELD";
  const filed = new Map((event.evidence ?? []).map((e) => [e.kind, e]));
  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="h3" component="h2">Evidence and handover to Digital Marketing</Typography>
        <Alert severity={event.evidence_overdue ? "error" : "warning"}>
          Both the signed attendance sheet and the lead list (with ICP fit and consent for every participant) are mandatory
          before you can submit. {event.h05_deadline_at ? `On-time deadline for full H05 credit: ${new Date(event.h05_deadline_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}.` : ""}
        </Alert>
        <ApiErrorAlert error={upload.error ?? submit.error} />
        {(["ATTENDANCE_SHEET", "LEAD_LIST"] as const).map((kind) => (
          <Stack key={kind} direction="row" spacing={2} sx={{ alignItems: "center" }}>
            <Typography sx={{ width: 240 }}>{EVIDENCE_LABEL[kind]}</Typography>
            {filed.get(kind)
              ? <Link href={hrIapApi.evidenceUrl(filed.get(kind)!.id)}>{filed.get(kind)!.original_filename}</Link>
              : <Chip size="small" color="error" label="Missing" />}
            {held && (
              <Button component="label" size="small">
                {filed.get(kind) ? "Replace" : "Choose file"}
                <input hidden type="file" aria-label={`Upload ${EVIDENCE_LABEL[kind]}`}
                  accept={kind === "LEAD_LIST" ? ".csv,.xlsx" : ".pdf,.png,.jpg,.jpeg"}
                  onChange={(e) => { const file = e.target.files?.[0]; if (file) upload.mutate({ kind, file }); }} />
              </Button>
            )}
          </Stack>
        ))}
        {held && (
          <Box>
            <Button variant="contained" disabled={submit.isPending || event.evidence_missing.length > 0} onClick={() => submit.mutate()}>
              Submit to Digital Marketing
            </Button>
          </Box>
        )}
        {event.handed_over_at && <Alert severity="success">Submitted {new Date(event.handed_over_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}.</Alert>}
      </Stack>
    </Paper>
  );
}

function ChangeSection({ event, refresh }: { event: IapEvent; refresh: () => void }) {
  const [date, setDate] = useState("");
  const [start, setStart] = useState(event.start_time?.slice(0, 5) ?? "");
  const [end, setEnd] = useState(event.end_time?.slice(0, 5) ?? "");
  const [reason, setReason] = useState("");
  const resched = useMutation({ mutationFn: () => hrIapApi.reschedule(event.id, { event_date: date, start_time: start, end_time: end, reason, version: event.version }), onSuccess: refresh });
  const cancel = useMutation({ mutationFn: () => hrIapApi.cancel(event.id, { reason, version: event.version }), onSuccess: refresh });
  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="h3" component="h2">Reschedule or cancel</Typography>
        <ApiErrorAlert error={resched.error ?? cancel.error} />
        <Stack direction="row" spacing={2}>
          <TextField size="small" type="date" label="New date" value={date} onChange={(e) => setDate(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
          <TextField size="small" type="time" label="Start" value={start} onChange={(e) => setStart(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
          <TextField size="small" type="time" label="End" value={end} onChange={(e) => setEnd(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
        </Stack>
        <TextField size="small" required label="Reason (mandatory)" value={reason} onChange={(e) => setReason(e.target.value)} />
        <Stack direction="row" spacing={2}>
          <Button variant="outlined" disabled={resched.isPending} onClick={() => resched.mutate()}>Reschedule</Button>
          <Button color="error" variant="outlined" disabled={cancel.isPending} onClick={() => cancel.mutate()}>Cancel event</Button>
        </Stack>
      </Stack>
    </Paper>
  );
}

/** One HR IAP event: details, the applied minimum, the H05 facts, date confirmation, session,
 * evidence and the full history. Used by HR (own events) and read-only by Admin / Boss. */
export function EventPage() {
  const { id } = useParams();
  const qc = useQueryClient();
  const access = useQuery({ queryKey: ["hriap-access"], queryFn: hrIapApi.access });
  const q = useQuery({ queryKey: ["hriap-event", id], queryFn: () => hrIapApi.event(Number(id)) });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["hriap-event", id] });
    void qc.invalidateQueries({ queryKey: ["hriap-events"] });
  };
  const e = q.data;
  if (q.error) return <ApiErrorAlert error={q.error} />;
  if (!e) return null;
  const mine = !!access.data?.is_hr;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">{e.org_name}{e.title ? `: ${e.title}` : ""}</Typography>
      <Stack direction="row" spacing={1}><Chip label={STATUS_LABEL[e.status]} />{e.revenue_share_reference && <Chip color="info" label="Revenue-share reference IAP (last two of the monthly target)" />}</Stack>
      <Paper sx={{ p: 2 }}>
        <Stack spacing={1}>
          <Row label="Organisation details" value={e.org_details} />
          <Row label="Contact" value={`${e.contact_person} · ${e.contact_mobile} · ${e.contact_email}`} />
          <Row label="Date and time" value={e.event_date ? `${e.event_date} ${e.start_time?.slice(0, 5)}–${e.end_time?.slice(0, 5)}` : "Not confirmed"} />
          <Row label="Venue / mode" value={e.venue ? `${e.venue} (${e.mode})` : null} />
          <Row label="HR owner" value={e.hr_owner} />
          <Row label="Minimum attendees applied" value={e.min_attendees_applied !== null ? `${e.min_attendees_applied} (${e.min_attendees_source === "KRA" ? "approved HR KRA" : "system default"})` : `Not yet applied; would be ${e.min_attendees_preview ?? "—"}`} />
          <Row label="Actual attendees" value={e.actual_attendees} />
          <Row label="H05 eligible / credit" value={e.h05_credit !== null ? `${e.h05_eligible ? "Eligible" : "Not eligible"} · credit ${e.h05_credit}` : null} />
          {e.schedule?.task_reference && <Row label="Pamphlet task" value={e.schedule.task_reference} />}
          {e.participants_summary && <Row label="Participants" value={`${e.participants_summary.total} listed · ${e.participants_summary.qualified} qualified · ${e.participants_summary.no_consent} without consent · ${e.participants_summary.invalid} invalid rows`} />}
        </Stack>
      </Paper>
      {mine && e.status === "DATE_PENDING" && <ConfirmSection event={e} refresh={refresh} />}
      {mine && e.status === "DATE_CONFIRMED" && (<><SessionSection event={e} refresh={refresh} /><ChangeSection event={e} refresh={refresh} /></>)}
      {mine && e.status === "HELD" && <SessionSection event={e} refresh={refresh} />}
      {(e.status === "HELD" || e.handed_over_at) && <EvidenceSection event={mine ? e : { ...e, status: "ASSIGNED" }} refresh={refresh} />}
      {e.status === "CANCELLED" && <Alert severity="warning">Cancelled: {e.cancel_reason}</Alert>}
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">History</Typography>
        {(e.transitions ?? []).map((t, i) => (
          <Typography key={i} variant="body2">{new Date(t.at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })} · {t.action}{t.to ? ` → ${t.to}` : ""}{t.reason ? ` · ${t.reason}` : ""}</Typography>
        ))}
        {(e.schedule?.changes ?? []).map((c, i) => (
          <Typography key={`s${i}`} variant="body2" color="text.secondary">Schedule: {c.old_date ?? "—"} → {c.new_date ?? "cancelled"} ({c.reason})</Typography>
        ))}
      </Paper>
    </Stack>
  );
}
