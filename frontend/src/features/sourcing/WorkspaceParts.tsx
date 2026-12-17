/** Calls, follow-ups, documents, assignment and timeline sections of the prospect page. */
import {
  Alert, Box, Button, Chip, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { serverFieldError } from "../insurance/clientPolicyLabels";
import { sourcingApi, type WsFollowUp, type Workspace } from "./sourcingApi";
import { ReasonDialog, isoToLocal, localToIso, nowLocal } from "./workspaceShared";

const KEY = ["sourcing"] as const;
const shrink = { inputLabel: { shrink: true } };
const MODES = [["CALL", "Call"], ["MEETING", "Meeting"], ["WHATSAPP", "WhatsApp"], ["EMAIL", "Email"], ["OTHER", "Other"]];
const OUTCOMES = [
  ["CONNECTED", "Connected"], ["NO_ANSWER", "No answer"], ["INTERESTED", "Interested"], ["CALLBACK", "Call back later"],
  ["NOT_INTERESTED", "Not interested"], ["OTHER", "Other"],
];

function useRefresh() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: KEY });
}

// --- B. call logging ---------------------------------------------------------------------------

export function CallsSection({ ws }: { ws: Workspace }) {
  const refresh = useRefresh();
  const empty = { contacted_at: nowLocal(), mode: "CALL", outcome: "CONNECTED", notes: "", next: "" };
  const [v, setV] = useState(empty);
  const [localError, setLocalError] = useState<Record<string, string>>({});
  const m = useMutation({
    mutationFn: () => sourcingApi.logContact(ws.id, {
      contacted_at: localToIso(v.contacted_at), mode: v.mode, outcome: v.outcome, notes: v.notes.trim(),
      next_followup_at: v.next ? localToIso(v.next) : null,
    }),
    onSuccess: () => { setV({ ...empty, contacted_at: nowLocal() }); refresh(); },
  });
  const err = (f: string) => localError[f] ?? serverFieldError(m.error, f);
  const submit = () => {
    const found: Record<string, string> = {};
    if (!v.notes.trim()) found.notes = "Write what was discussed.";
    if (!v.contacted_at) found.contacted_at = "Enter the call date and time.";
    setLocalError(found);
    if (!Object.keys(found).length) m.mutate();
  };
  return (
    <Paper id="calls-form" tabIndex={-1} sx={{ p: 2 }} aria-labelledby="calls-title">
      <Typography id="calls-title" variant="h3" component="h2">Call log</Typography>
      {ws.abilities.can_work && (
        <Stack spacing={1.5} sx={{ my: 1.5 }}>
          <Stack direction={{ xs: "column", md: "row" }} spacing={1}>
            <TextField size="small" type="datetime-local" label="Call date and time" value={v.contacted_at} slotProps={shrink}
              error={!!err("contacted_at")} helperText={err("contacted_at")} onChange={(e) => setV({ ...v, contacted_at: e.target.value })} />
            <TextField select size="small" label="Mode" value={v.mode} sx={{ minWidth: 130 }} onChange={(e) => setV({ ...v, mode: e.target.value })}>
              {MODES.map(([k, l]) => <MenuItem key={k} value={k}>{l}</MenuItem>)}
            </TextField>
            <TextField select size="small" label="Outcome" value={v.outcome} sx={{ minWidth: 170 }} error={!!err("outcome")}
              helperText={err("outcome")} onChange={(e) => setV({ ...v, outcome: e.target.value })}>
              {OUTCOMES.map(([k, l]) => <MenuItem key={k} value={k}>{l}</MenuItem>)}
            </TextField>
            <TextField size="small" type="datetime-local" label="Next follow-up (optional)" value={v.next} slotProps={shrink}
              error={!!err("next_followup_at")} helperText={err("next_followup_at")} onChange={(e) => setV({ ...v, next: e.target.value })} />
          </Stack>
          <TextField size="small" multiline minRows={2} label="Call notes" value={v.notes} error={!!err("notes")}
            helperText={err("notes")} onChange={(e) => setV({ ...v, notes: e.target.value })} />
          <ApiErrorAlert error={Object.keys(localError).length ? null : m.error} />
          <Button variant="contained" onClick={submit} disabled={m.isPending} sx={{ alignSelf: "flex-start" }}>Log call</Button>
        </Stack>
      )}
      <Table size="small" aria-label="Calls">
        <TableHead><TableRow><TableCell>When</TableCell><TableCell>Caller</TableCell><TableCell>Mode</TableCell><TableCell>Outcome</TableCell><TableCell>Notes</TableCell><TableCell>Next follow-up</TableCell></TableRow></TableHead>
        <TableBody>
          {ws.contacts.map((c) => (
            <TableRow key={c.id}>
              <TableCell><DateTimeText value={c.contacted_at} /></TableCell><TableCell>{c.caller?.full_name ?? "—"}</TableCell>
              <TableCell>{c.mode_label}</TableCell><TableCell>{c.outcome_label}</TableCell><TableCell>{c.notes}</TableCell>
              <TableCell><DateTimeText value={c.next_followup_at} /></TableCell>
            </TableRow>
          ))}
          {ws.contacts.length === 0 && <TableRow><TableCell colSpan={6}>No calls logged yet.</TableCell></TableRow>}
        </TableBody>
      </Table>
    </Paper>
  );
}

// --- C. follow-ups -----------------------------------------------------------------------------

const FU_COLOR = { PENDING: "warning", COMPLETED: "success", RESCHEDULED: "default", CANCELLED: "default" } as const;

export function FollowUpsSection({ ws }: { ws: Workspace }) {
  const refresh = useRefresh();
  const [due, setDue] = useState("");
  const [note, setNote] = useState("");
  const [editing, setEditing] = useState<{ fu: WsFollowUp; due: string; note: string } | null>(null);
  const [dialog, setDialog] = useState<{ kind: "reschedule" | "cancel"; fu: WsFollowUp } | null>(null);
  const add = useMutation({
    mutationFn: () => sourcingApi.addFollowUp(ws.id, { due_at: localToIso(due), note: note.trim() }),
    onSuccess: () => { setDue(""); setNote(""); refresh(); },
  });
  const edit = useMutation({
    mutationFn: () => sourcingApi.editFollowUp(editing!.fu.id, { due_at: localToIso(editing!.due), note: editing!.note }),
    onSuccess: () => { setEditing(null); refresh(); },
  });
  const complete = useMutation({ mutationFn: (id: number) => sourcingApi.completeFollowUp(id), onSuccess: refresh });
  const resched = useMutation({
    mutationFn: ({ fu, reason, when }: { fu: WsFollowUp; reason: string; when: string }) =>
      sourcingApi.rescheduleFollowUp(fu.id, localToIso(when), reason),
    onSuccess: () => { setDialog(null); refresh(); },
  });
  const cancel = useMutation({
    mutationFn: ({ fu, reason }: { fu: WsFollowUp; reason: string }) => sourcingApi.cancelFollowUp(fu.id, reason),
    onSuccess: () => { setDialog(null); refresh(); },
  });
  const manage = ws.abilities.can_manage_followups;
  const overdue = ws.followups.filter((f) => f.overdue).length;
  return (
    <Paper sx={{ p: 2 }} aria-labelledby="fu-title">
      <Typography id="fu-title" variant="h3" component="h2">Follow-ups</Typography>
      {overdue > 0 && <Alert severity="error" role="alert" sx={{ my: 1 }}>{overdue} follow-up{overdue > 1 ? "s are" : " is"} overdue.</Alert>}
      {manage && (
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ my: 1.5 }}>
          <TextField size="small" type="datetime-local" label="Follow-up date and time" value={due} slotProps={shrink}
            error={!!serverFieldError(add.error, "due_at")} helperText={serverFieldError(add.error, "due_at")} onChange={(e) => setDue(e.target.value)} />
          <TextField size="small" fullWidth label="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
          <Button variant="contained" disabled={!due || add.isPending} onClick={() => add.mutate()}>Add follow-up</Button>
        </Stack>
      )}
      <ApiErrorAlert error={serverFieldError(add.error, "due_at") ? null : (add.error ?? complete.error ?? edit.error)} />
      <Table size="small" aria-label="Follow-ups">
        <TableHead><TableRow><TableCell>Due</TableCell><TableCell>Status</TableCell><TableCell>Assigned to</TableCell><TableCell>Note / outcome</TableCell><TableCell /></TableRow></TableHead>
        <TableBody>
          {ws.followups.map((f) => (
            <TableRow key={f.id} sx={f.overdue ? { bgcolor: "error.light" } : undefined}>
              <TableCell><DateTimeText value={f.due_at} /></TableCell>
              <TableCell>
                <Chip size="small" color={FU_COLOR[f.status]} label={f.status_label} />
                {f.overdue && <Chip size="small" color="error" label="Overdue" sx={{ ml: 0.5 }} />}
              </TableCell>
              <TableCell>{f.assigned_employee?.full_name ?? "—"}</TableCell>
              <TableCell>
                {f.note}{f.outcome ? ` — ${f.outcome}` : ""}
                {f.reschedule_reason ? <Typography variant="caption" sx={{ display: "block" }}>Rescheduled: {f.reschedule_reason}</Typography> : null}
              </TableCell>
              <TableCell>
                {manage && f.status === "PENDING" && (
                  <Stack direction="row" spacing={0.5}>
                    <Button size="small" onClick={() => complete.mutate(f.id)}>Done</Button>
                    {!f.overdue && <Button size="small" onClick={() => setEditing({ fu: f, due: isoToLocal(f.due_at), note: f.note })}>Edit</Button>}
                    <Button size="small" onClick={() => setDialog({ kind: "reschedule", fu: f })}>Reschedule</Button>
                    <Button size="small" color="error" onClick={() => setDialog({ kind: "cancel", fu: f })}>Cancel</Button>
                  </Stack>
                )}
              </TableCell>
            </TableRow>
          ))}
          {ws.followups.length === 0 && <TableRow><TableCell colSpan={5}>No follow-ups.</TableCell></TableRow>}
        </TableBody>
      </Table>
      {editing && (
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ mt: 1.5 }} role="group" aria-label="Edit follow-up">
          <TextField size="small" type="datetime-local" label="New date and time" value={editing.due} slotProps={shrink}
            onChange={(e) => setEditing({ ...editing, due: e.target.value })} />
          <TextField size="small" fullWidth label="Note" value={editing.note} onChange={(e) => setEditing({ ...editing, note: e.target.value })} />
          <Button variant="contained" disabled={edit.isPending} onClick={() => edit.mutate()}>Save</Button>
          <Button onClick={() => setEditing(null)}>Close</Button>
        </Stack>
      )}
      {dialog?.kind === "reschedule" && (
        <ReasonDialog title="Reschedule follow-up" label="Reason for rescheduling" confirm="Reschedule" pending={resched.isPending}
          error={resched.error} extra={{ label: "New date and time", type: "datetime-local" }} onClose={() => setDialog(null)}
          onConfirm={(reason, when) => resched.mutate({ fu: dialog.fu, reason, when: when ?? "" })} />
      )}
      {dialog?.kind === "cancel" && (
        <ReasonDialog title="Cancel follow-up" label="Reason" confirm="Cancel follow-up" color="error" pending={cancel.isPending}
          error={cancel.error} onClose={() => setDialog(null)} onConfirm={(reason) => cancel.mutate({ fu: dialog.fu, reason })} />
      )}
    </Paper>
  );
}

// --- documents ---------------------------------------------------------------------------------

export function DocumentsSection({ ws }: { ws: Workspace }) {
  const refresh = useRefresh();
  const [v, setV] = useState({ title: "", reference: "" });
  const m = useMutation({
    mutationFn: () => sourcingApi.addDocument(ws.id, { title: v.title.trim(), reference: v.reference.trim() }),
    onSuccess: () => { setV({ title: "", reference: "" }); refresh(); },
  });
  return (
    <Paper sx={{ p: 2 }} aria-labelledby="docs-title">
      <Typography id="docs-title" variant="h3" component="h2">Documents</Typography>
      <Typography variant="body2" color="text.secondary">CFS One records the document name and where it is kept (file name, drive link or note). It does not store the file.</Typography>
      {ws.abilities.can_work && (
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ my: 1.5 }}>
          <TextField size="small" label="Document" value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} />
          <TextField size="small" fullWidth label="File name, link or note" value={v.reference} onChange={(e) => setV({ ...v, reference: e.target.value })} />
          <Button variant="contained" disabled={!v.title.trim() || !v.reference.trim() || m.isPending} onClick={() => m.mutate()}>Add document</Button>
        </Stack>
      )}
      <ApiErrorAlert error={m.error} />
      <Box component="ul" aria-label="Documents" sx={{ m: 0, pl: 2.5 }}>
        {ws.documents.map((d) => (
          <li key={d.id}><Typography variant="body2">{d.title} — {d.reference} · {d.uploaded_by ?? "—"} · <DateTimeText value={d.created_at} /></Typography></li>
        ))}
        {ws.documents.length === 0 && <li><Typography variant="body2">No documents recorded.</Typography></li>}
      </Box>
    </Paper>
  );
}

// --- assignment --------------------------------------------------------------------------------

export function AssignmentSection({ ws }: { ws: Workspace }) {
  const refresh = useRefresh();
  const [emp, setEmp] = useState("");
  const [reason, setReason] = useState("");
  const m = useMutation({
    mutationFn: (body: { claim?: boolean; employee?: number | null; reason?: string }) => sourcingApi.assign(ws.id, ws.version, body),
    onSuccess: () => { setEmp(""); setReason(""); refresh(); },
  });
  return (
    <Paper id="assignment-form" tabIndex={-1} sx={{ p: 2 }} aria-labelledby="assign-title">
      <Typography id="assign-title" variant="h3" component="h2">Assignment</Typography>
      {ws.abilities.can_claim && <Button sx={{ my: 1 }} variant="contained" onClick={() => m.mutate({ claim: true })}>Claim this prospect</Button>}
      {ws.abilities.can_assign && (
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ my: 1.5 }}>
          <TextField select size="small" label={ws.info.processing_employee ? "Reassign to" : "Assign to"} value={emp} sx={{ minWidth: 220 }} onChange={(e) => setEmp(e.target.value)}>
            {ws.assignable_employees.filter((e) => e.id !== ws.info.processing_employee?.id).map((e) => <MenuItem key={e.id} value={String(e.id)}>{e.full_name}</MenuItem>)}
          </TextField>
          <TextField size="small" fullWidth label="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />
          <Button variant="contained" disabled={!emp || m.isPending} onClick={() => m.mutate({ employee: Number(emp), reason })}>
            {ws.info.processing_employee ? "Reassign" : "Assign"}
          </Button>
        </Stack>
      )}
      <ApiErrorAlert error={m.error} />
      <Table size="small" aria-label="Assignment history">
        <TableHead><TableRow><TableCell>When</TableCell><TableCell>Kind</TableCell><TableCell>Assigned to</TableCell><TableCell>From</TableCell><TableCell>Assigned by</TableCell><TableCell>Reason</TableCell></TableRow></TableHead>
        <TableBody>
          {ws.assignments.map((a) => (
            <TableRow key={a.id}>
              <TableCell><DateTimeText value={a.assigned_at} /></TableCell><TableCell>{a.kind_label}</TableCell>
              <TableCell>{a.employee.full_name}</TableCell><TableCell>{a.previous_employee?.full_name ?? "—"}</TableCell>
              <TableCell>{a.assigned_by ?? "—"}</TableCell><TableCell>{a.reason}</TableCell>
            </TableRow>
          ))}
          {ws.assignments.length === 0 && <TableRow><TableCell colSpan={6}>Not assigned yet.</TableCell></TableRow>}
        </TableBody>
      </Table>
    </Paper>
  );
}

// --- D. timeline -------------------------------------------------------------------------------

const KIND_LABEL: Record<string, string> = {
  SUBMITTED: "Submitted", ASSIGNED: "Assigned / reassigned", STATUS: "Status changed", CALL: "Call", CONTACT: "Call logged",
  NOTE: "Note", LINKED: "Transaction linked", COMPLETED: "Completed", CREDITED: "Source employee credited",
  REVERSED: "Credit reversed", CORRECTED: "Credit corrected", STAGE_CHANGE: "Stage changed", FOLLOWUP: "Follow-up",
  DOCUMENT: "Document", OWNER: "Relationship Manager selected", EVIDENCE: "Evidence submitted",
  AUTO_VERIFIED: "Automatically verified", CLIENT: "Client created / linked", NOT_INTERESTED: "Not interested", REOPENED: "Reopened",
  SLA_STARTED: "Stage clock started", SLA_DONE: "Stage completed", SLA_OVERDUE: "Stage overdue", OVERDUE_REASON: "Overdue reason given",
  QUOTATION: "Insurance quotation", QUOTE_DECISION: "Client decision on quotation", PAYMENT: "Payment", PROPOSAL: "Product proposal",
  REQUEST: "Operations request", PURCHASE: "Purchase", LOAN_P4: "Loan referral step",
};

export function TimelineSection({ id, version, status }: { id: number; version: number; status: string }) {
  const events = useQuery({ queryKey: [...KEY, "events", id, version, status], queryFn: () => sourcingApi.events(id) });
  return (
    <Paper sx={{ p: 2 }} aria-labelledby="timeline-title">
      <Typography id="timeline-title" variant="h3" component="h2">Timeline</Typography>
      <ApiErrorAlert error={events.error} />
      <Box component="ol" aria-label="Progress timeline" sx={{ m: 0, pl: 2.5 }}>
        {(events.data ?? []).map((e) => (
          <li key={e.id}>
            <Typography variant="body2">
              <DateTimeText value={e.created_at} /> · <strong>{e.origin === "insurance" ? "Insurance: " : ""}{KIND_LABEL[e.kind] ?? e.kind}</strong>
              {e.new_status && e.old_status !== e.new_status ? ` (${e.old_status ? `${e.old_status} → ` : ""}${e.new_status})` : ""}
              {" "}· {e.actor_name ?? "system"}{e.note ? ` — ${e.note}` : ""}
            </Typography>
          </li>
        ))}
        {events.data?.length === 0 && <li><Typography variant="body2">No history yet.</Typography></li>}
      </Box>
    </Paper>
  );
}
