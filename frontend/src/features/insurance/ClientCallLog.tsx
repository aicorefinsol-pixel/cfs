/** Insurance Client call log / call history (4 Nov 2026, approved plan Part E, D4-D8).
 *
 * Shown on the existing Insurance Client profile. Newest first; "Add call log" records a call
 * (called by = the signed-in user, call time = now, both set by the server). The creator edits
 * their own entries; an Insurance Manager edits any entry and alone corrects the call date and
 * time (the server decides and enforces this; the buttons only follow its `can_edit` /
 * `can_correct_time` flags). Entries are never deleted; every edit is recorded in Client history.
 * "Next follow-up" is information only: it creates no task, follow-up or reminder. Separate from
 * CRM activities, lead calls and prospect contacts. */
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import type { InsuranceClient } from "./clientPolicyApi";
import {
  CALL_OUTCOME_LABEL, CALL_TYPE_LABEL, formatDate, isVersionConflict, serverFieldError, unplacedFieldErrors,
} from "./clientPolicyLabels";
import { SuccessNote } from "./ClientPolicyShared";

// --- API -----------------------------------------------------------------------------------

export type CallType = "INCOMING" | "OUTGOING";
export type CallOutcome = "CONNECTED" | "NO_ANSWER" | "BUSY" | "CALL_BACK_REQUESTED" | "OTHER";

export interface InsuranceClientCall {
  id: number;
  client: number;
  called_at: string;
  called_by: number;
  called_by_name: string | null;
  call_type: CallType;
  call_type_label: string;
  contact_person: string;
  duration_minutes: number | null;
  notes: string;
  outcome: CallOutcome;
  outcome_label: string;
  next_follow_up_on: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  updated_by_name: string | null;
  can_edit: boolean;
  can_correct_time: boolean;
}

export interface InsuranceClientCallInput {
  call_type: CallType;
  contact_person: string;
  duration_minutes?: number | null;
  notes: string;
  outcome: CallOutcome;
  next_follow_up_on?: string | null;
}

export type InsuranceClientCallUpdate = Partial<InsuranceClientCallInput> & { version: number; called_at?: string };

export const insuranceClientCallApi = {
  list: (clientId: number, page: number) =>
    api<Paginated<InsuranceClientCall>>(`/insurance/clients/${clientId}/calls/`, { query: { page } }),
  create: (clientId: number, input: InsuranceClientCallInput) =>
    api<InsuranceClientCall>(`/insurance/clients/${clientId}/calls/`, { method: "POST", body: input }),
  update: (clientId: number, callId: number, input: InsuranceClientCallUpdate) =>
    api<InsuranceClientCall>(`/insurance/clients/${clientId}/calls/${callId}/`, { method: "PATCH", body: input }),
};

const callKeys = {
  all: (clientId: number) => ["insurance", "clients", "calls", clientId] as const,
  page: (clientId: number, page: number) => ["insurance", "clients", "calls", clientId, page] as const,
};

function useSavedCall(clientId: number) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: callKeys.all(clientId) });
    void qc.invalidateQueries({ queryKey: ["insurance", "clients", "history", clientId] }); // edits appear there
  };
}

// --- IST date-time helpers (the server stores aware timestamps; the form edits IST) -----------

const IST_PARTS = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});

/** "2026-11-04T10:30:00Z" -> "2026-11-04T16:00" (IST, for a datetime-local field). */
export function toIstInput(value: string): string {
  const parts = Object.fromEntries(IST_PARTS.formatToParts(new Date(value)).map((p) => [p.type, p.value]));
  const hour = parts.hour === "24" ? "00" : parts.hour;
  return `${parts.year}-${parts.month}-${parts.day}T${hour}:${parts.minute}`;
}

/** "2026-11-04T16:00" (IST) -> "2026-11-04T16:00:00+05:30". */
export const fromIstInput = (value: string) => `${value}:00+05:30`;

// --- form ----------------------------------------------------------------------------------

type Values = {
  called_at: string; call_type: CallType | ""; contact_person: string; duration_minutes: string;
  notes: string; outcome: CallOutcome | ""; next_follow_up_on: string;
};
type Errors = Partial<Record<keyof Values, string>>;
const FIELDS = ["called_at", "call_type", "contact_person", "duration_minutes", "notes", "outcome", "next_follow_up_on"] as const;

export function validateCall(v: Values, withTime: boolean): Errors {
  const errors: Errors = {};
  if (withTime && !v.called_at) errors.called_at = "Enter the date and time of the call.";
  if (!v.call_type) errors.call_type = "Choose incoming or outgoing.";
  if (!v.contact_person.trim()) errors.contact_person = "Enter who you spoke to.";
  else if (v.contact_person.trim().length > 150) errors.contact_person = "At most 150 characters.";
  const d = v.duration_minutes.trim();
  if (d && (!/^\d+$/.test(d) || Number(d) > 600)) errors.duration_minutes = "Enter whole minutes, 0 to 600.";
  if (!v.notes.trim()) errors.notes = "Enter the discussion notes.";
  else if (v.notes.trim().length > 2000) errors.notes = "At most 2000 characters.";
  if (!v.outcome) errors.outcome = "Choose the outcome.";
  return errors;
}

function initial(client: InsuranceClient, call: InsuranceClientCall | null): Values {
  if (!call) {
    return { called_at: "", call_type: "", contact_person: client.name, duration_minutes: "", notes: "", outcome: "", next_follow_up_on: "" };
  }
  return {
    called_at: toIstInput(call.called_at), call_type: call.call_type, contact_person: call.contact_person,
    duration_minutes: call.duration_minutes === null ? "" : String(call.duration_minutes), notes: call.notes,
    outcome: call.outcome, next_follow_up_on: call.next_follow_up_on ?? "",
  };
}

function toInput(v: Values): InsuranceClientCallInput {
  const d = v.duration_minutes.trim();
  return {
    call_type: v.call_type as CallType, contact_person: v.contact_person.trim(), notes: v.notes.trim(),
    outcome: v.outcome as CallOutcome, duration_minutes: d ? Number(d) : null, next_follow_up_on: v.next_follow_up_on || null,
  };
}

/** Only the changed fields go to the server (the history then shows exactly what changed). */
function changedFields(before: Values, after: Values, withTime: boolean): Omit<InsuranceClientCallUpdate, "version"> {
  const a = toInput(after);
  const b = toInput(before);
  const out: Record<string, unknown> = {};
  for (const key of Object.keys(a) as (keyof InsuranceClientCallInput)[]) {
    if (a[key] !== b[key]) out[key] = a[key];
  }
  if (withTime && after.called_at !== before.called_at) out.called_at = fromIstInput(after.called_at);
  return out;
}

export function CallLogDialog({ client, call, onClose, onSaved }: {
  client: InsuranceClient; call: InsuranceClientCall | null; onClose: () => void; onSaved: (message: string) => void;
}) {
  const start = initial(client, call);
  const [v, setV] = useState<Values>(start);
  const [errors, setErrors] = useState<Errors>({});
  const [nothing, setNothing] = useState(false);
  const saved = useSavedCall(client.id);
  const withTime = !!call?.can_correct_time;
  const save = useMutation({
    mutationFn: (body: InsuranceClientCallInput | InsuranceClientCallUpdate) => call
      ? insuranceClientCallApi.update(client.id, call.id, body as InsuranceClientCallUpdate)
      : insuranceClientCallApi.create(client.id, body as InsuranceClientCallInput),
    onSuccess: () => { saved(); onSaved(call ? "Call log updated." : "Call logged."); },
  });
  const errorFor = (f: keyof Values) => errors[f] ?? serverFieldError(save.error, f);
  const extra = unplacedFieldErrors(save.error, FIELDS);
  const conflict = isVersionConflict(save.error);

  const submit = () => {
    const found = validateCall(v, withTime);
    setErrors(found);
    setNothing(false);
    if (Object.keys(found).length) return;
    if (!call) { save.mutate(toInput(v)); return; }
    const changes = changedFields(start, v, withTime);
    if (!Object.keys(changes).length) { setNothing(true); return; }
    save.mutate({ version: call.version, ...changes });
  };
  const set = (f: keyof Values) => (e: { target: { value: string } }) => {
    setV({ ...v, [f]: e.target.value });
    if (errors[f]) setErrors({ ...errors, [f]: undefined });
  };
  const title = call ? "Edit call log" : `Add call log for ${client.name}`;

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="call-log-title">
      <DialogTitle id="call-log-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {!call && <Typography variant="body2" color="text.secondary">The call is recorded under your name at the current date and time.</Typography>}
          {call && !withTime && (
            <Typography variant="body2" color="text.secondary">
              Called <DateTimeText value={call.called_at} /> by {call.called_by_name ?? "—"}. Only an Insurance Manager can correct the call date and time.
            </Typography>
          )}
          {withTime && (
            <TextField size="small" type="datetime-local" label="Call date and time (IST)" value={v.called_at} required
              InputLabelProps={{ shrink: true }} error={!!errorFor("called_at")} helperText={errorFor("called_at")} onChange={set("called_at")} />
          )}
          <TextField select size="small" label="Call type" value={v.call_type} required
            error={!!errorFor("call_type")} helperText={errorFor("call_type")} onChange={set("call_type")}>
            {(Object.keys(CALL_TYPE_LABEL) as CallType[]).map((k) => <MenuItem key={k} value={k}>{CALL_TYPE_LABEL[k]}</MenuItem>)}
          </TextField>
          <TextField size="small" label="Contact person" value={v.contact_person} required
            error={!!errorFor("contact_person")} helperText={errorFor("contact_person")} onChange={set("contact_person")} />
          <TextField size="small" label="Duration (minutes)" value={v.duration_minutes} inputMode="numeric"
            error={!!errorFor("duration_minutes")} helperText={errorFor("duration_minutes") ?? "Optional."} onChange={set("duration_minutes")} />
          <TextField size="small" label="Discussion notes" value={v.notes} required multiline minRows={3}
            error={!!errorFor("notes")} helperText={errorFor("notes")} onChange={set("notes")} />
          <TextField select size="small" label="Outcome" value={v.outcome} required
            error={!!errorFor("outcome")} helperText={errorFor("outcome")} onChange={set("outcome")}>
            {(Object.keys(CALL_OUTCOME_LABEL) as CallOutcome[]).map((k) => <MenuItem key={k} value={k}>{CALL_OUTCOME_LABEL[k]}</MenuItem>)}
          </TextField>
          <TextField size="small" type="date" label="Next follow-up date" value={v.next_follow_up_on} InputLabelProps={{ shrink: true }}
            error={!!errorFor("next_follow_up_on")}
            helperText={errorFor("next_follow_up_on") ?? "Optional. For information only: no task or reminder is created."}
            onChange={set("next_follow_up_on")} />
          {nothing && <Alert severity="info">Nothing was changed.</Alert>}
          {conflict && <Alert severity="warning" role="alert">This call log was changed by someone else. Close, reload and try again.</Alert>}
          {extra.length > 0 && <Alert severity="error" role="alert">{extra.join(" ")}</Alert>}
          {!conflict && !extra.length && !FIELDS.some((f) => serverFieldError(save.error, f)) && <ApiErrorAlert error={save.error} />}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={save.isPending}>{call ? "Save changes" : "Save call log"}</Button>
      </DialogActions>
    </Dialog>
  );
}

// --- section on the client profile ----------------------------------------------------------

const PAGE_SIZE = 25; // the server's StandardPagination page size

export function ClientCallLogSection({ client }: { client: InsuranceClient }) {
  const [page, setPage] = useState(0);
  const calls = useQuery({
    queryKey: callKeys.page(client.id, page),
    queryFn: () => insuranceClientCallApi.list(client.id, page + 1),
    placeholderData: keepPreviousData,
  });
  const [editing, setEditing] = useState<InsuranceClientCall | "new" | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const rows = calls.data?.results ?? [];
  const columns: Column<InsuranceClientCall>[] = [
    { key: "when", header: "Date and time", render: (r) => <DateTimeText value={r.called_at} /> },
    { key: "type", header: "Type", render: (r) => r.call_type_label },
    { key: "contact", header: "Contact person", render: (r) => r.contact_person },
    { key: "outcome", header: "Outcome", render: (r) => <strong>{r.outcome_label}</strong> },
    { key: "duration", header: "Duration", render: (r) => (r.duration_minutes === null ? "—" : `${r.duration_minutes} min`) },
    { key: "next", header: "Next follow-up", render: (r) => formatDate(r.next_follow_up_on) },
    { key: "by", header: "Called by", render: (r) => r.called_by_name ?? "—" },
    { key: "notes", header: "Discussion notes", render: (r) => <Box sx={{ whiteSpace: "pre-wrap", maxWidth: 360 }}>{r.notes}</Box> },
    { key: "edit", header: "", render: (r) => r.can_edit
      ? <Button size="small" onClick={() => { setDone(null); setEditing(r); }} aria-label={`Edit call of ${r.contact_person}`}>Edit</Button>
      : null },
  ];
  return (
    <Box>
      <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 1 }}>
        <Typography variant="h3" component="h2">Call history</Typography>
        <Button variant="outlined" onClick={() => { setDone(null); setEditing("new"); }}>Add call log</Button>
      </Stack>
      <SuccessNote message={done} onClose={() => setDone(null)} />
      {calls.isError && <ApiErrorAlert error={calls.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption={`Call history of ${client.name}`} columns={columns} rows={rows} getRowId={(r) => r.id}
          loading={calls.isLoading} total={calls.data?.count ?? 0} page={page} pageSize={PAGE_SIZE} onPageChange={setPage}
          emptyMessage="No calls logged yet. Use Add call log after a call." />
      </Box>
      {editing && (
        <CallLogDialog client={client} call={editing === "new" ? null : editing} onClose={() => setEditing(null)}
          onSaved={(message) => { setEditing(null); setDone(message); }} />
      )}
    </Box>
  );
}
