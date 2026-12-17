import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, Table, TableBody, TableCell,
  TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hrIapApi } from "./api";
import { OUTCOME_LABEL, type Outcome, type Prospect } from "./types";

const EMPTY = {
  org_name: "", org_type: "", address: "", location: "", city: "", contact_person: "", designation: "",
  mobile: "", email: "", staff_strength: "", initial_remarks: "",
};

function fmt(value: string | null) {
  return value ? new Date(value).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) : "—";
}

function QueueTable({ title, rows, onOpen }: { title: string; rows: Prospect[]; onOpen: (p: Prospect) => void }) {
  return (
    <Stack spacing={1}>
      <Typography variant="h3" component="h2">{title} ({rows.length})</Typography>
      <Table size="small" aria-label={title}>
        <TableBody>
          {rows.map((p) => (
            <TableRow key={p.id}>
              <TableCell>{fmt(p.next_followup_at)}</TableCell>
              <TableCell>{p.org_name}</TableCell>
              <TableCell>{p.contact_person} · {p.mobile}</TableCell>
              <TableCell><Button size="small" onClick={() => onOpen(p)}>Log call</Button></TableCell>
            </TableRow>
          ))}
          {rows.length === 0 && <TableRow><TableCell colSpan={4}>None.</TableCell></TableRow>}
        </TableBody>
      </Table>
    </Stack>
  );
}

function CallDialog({ prospect, onClose, onInterested }: { prospect: Prospect | null; onClose: () => void; onInterested: () => void }) {
  const qc = useQueryClient();
  const [outcome, setOutcome] = useState<Outcome>("NO_ANSWER");
  const [notes, setNotes] = useState("");
  const [next, setNext] = useState("");
  const [reason, setReason] = useState("");
  const [resched, setResched] = useState(false);
  const [rReason, setRReason] = useState("");
  const detail = useQuery({ queryKey: ["hriap-prospect", prospect?.id], queryFn: () => hrIapApi.prospect(prospect!.id), enabled: !!prospect });
  const save = useMutation({
    mutationFn: () => hrIapApi.logCall(prospect!.id, {
      called_at: new Date().toISOString(), outcome, notes,
      next_followup_at: next ? `${next}:00+05:30` : null, not_interested_reason: reason, version: prospect!.version,
    }),
    onSuccess: async (result) => {
      await qc.invalidateQueries({ queryKey: ["hriap-followups"] });
      await qc.invalidateQueries({ queryKey: ["hriap-prospects"] });
      await qc.invalidateQueries({ queryKey: ["hriap-events"] });
      onClose();
      if (result.event_id) onInterested();
    },
  });
  const move = useMutation({
    mutationFn: () => hrIapApi.rescheduleFollowup(prospect!.id, { next_followup_at: `${next}:00+05:30`, reason: rReason, version: prospect!.version }),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["hriap-followups"] }); onClose(); },
  });
  const fields = save.error instanceof ApiError ? save.error.fields : {};
  return (
    <Dialog open={!!prospect} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{prospect?.org_name}: log a call</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <ApiErrorAlert error={save.error ?? move.error} />
          <TextField select size="small" label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as Outcome)}>
            {(Object.keys(OUTCOME_LABEL) as Outcome[]).map((o) => <MenuItem key={o} value={o}>{OUTCOME_LABEL[o]}</MenuItem>)}
          </TextField>
          <TextField size="small" label="Notes" multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
          {(outcome === "NO_ANSWER" || outcome === "BUSY_CALL_BACK" || resched) && (
            <TextField size="small" type="datetime-local" label="Next follow-up (IST)" value={next} onChange={(e) => setNext(e.target.value)}
              slotProps={{ inputLabel: { shrink: true } }} error={!!fields.next_followup_at} helperText={fields.next_followup_at?.[0]} />
          )}
          {outcome === "NOT_INTERESTED" && (
            <TextField size="small" required label="Reason for not interested" value={reason} onChange={(e) => setReason(e.target.value)}
              error={!!fields.not_interested_reason} helperText={fields.not_interested_reason?.[0] ?? "Mandatory. The follow-up is closed and the history is kept."} />
          )}
          {outcome === "INTERESTED" && <Alert severity="info">One event draft is created in the IAP Recorder.</Alert>}
          {resched && <TextField size="small" required label="Reason for rescheduling" value={rReason} onChange={(e) => setRReason(e.target.value)} />}
          <Typography variant="subtitle2">Call history</Typography>
          {(detail.data?.calls ?? []).map((c) => (
            <Typography key={c.id} variant="body2">{fmt(c.called_at)} · {OUTCOME_LABEL[c.outcome]}{c.notes ? ` · ${c.notes}` : ""}</Typography>
          ))}
          {(detail.data?.followup_changes ?? []).map((c, i) => (
            <Typography key={i} variant="body2" color="text.secondary">Rescheduled {fmt(c.old_at)} to {fmt(c.new_at)}: {c.reason}</Typography>
          ))}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={() => setResched((v) => !v)}>{resched ? "Cancel reschedule" : "Reschedule follow-up"}</Button>
        <Button onClick={onClose}>Close</Button>
        {resched
          ? <Button variant="contained" disabled={move.isPending} onClick={() => move.mutate()}>Save new follow-up</Button>
          : <Button variant="contained" disabled={save.isPending} onClick={() => save.mutate()}>Save call</Button>}
      </DialogActions>
    </Dialog>
  );
}

/** Pre-IAP Leads: organisation prospects (not CRM customer leads). Follow-up queues come first. */
export function PreIapTab({ onOpenRecorder }: { onOpenRecorder: () => void }) {
  const qc = useQueryClient();
  const queues = useQuery({ queryKey: ["hriap-followups"], queryFn: hrIapApi.followups });
  const list = useQuery({ queryKey: ["hriap-prospects"], queryFn: hrIapApi.prospects });
  const [open, setOpen] = useState<Prospect | null>(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const create = useMutation({
    mutationFn: () => hrIapApi.createProspect({ ...form, staff_strength: form.staff_strength || null }),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["hriap-prospects"] }); setAdding(false); setForm(EMPTY); },
  });
  const fields = create.error instanceof ApiError ? create.error.fields : {};
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });
  const q = queues.data;
  return (
    <Stack spacing={3}>
      <ApiErrorAlert error={queues.error ?? list.error} />
      <QueueTable title="Due today" rows={q?.due_today ?? []} onOpen={setOpen} />
      <QueueTable title="Overdue" rows={q?.overdue ?? []} onOpen={setOpen} />
      <QueueTable title="Upcoming" rows={q?.upcoming ?? []} onOpen={setOpen} />
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
        <Typography variant="h3" component="h2">All prospects</Typography>
        <Button variant="contained" onClick={() => setAdding(true)}>Add prospect</Button>
      </Stack>
      <Table size="small" aria-label="Prospects">
        <TableHead><TableRow><TableCell>Organisation</TableCell><TableCell>Contact</TableCell><TableCell>City</TableCell><TableCell>Status</TableCell><TableCell /></TableRow></TableHead>
        <TableBody>
          {(list.data ?? []).map((p) => (
            <TableRow key={p.id}>
              <TableCell>{p.org_name}</TableCell><TableCell>{p.contact_person} · {p.mobile}</TableCell><TableCell>{p.city}</TableCell>
              <TableCell>{p.status === "NOT_INTERESTED" ? `Not interested: ${p.not_interested_reason}` : p.status === "INTERESTED" ? "Interested (see IAP Recorder)" : p.status === "CLOSED" ? "Closed" : "Open"}</TableCell>
              <TableCell>{p.status === "OPEN" ? <Button size="small" onClick={() => setOpen(p)}>Log call</Button> : null}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <CallDialog prospect={open} onClose={() => setOpen(null)} onInterested={onOpenRecorder} />
      <Dialog open={adding} onClose={() => setAdding(false)} fullWidth maxWidth="sm">
        <DialogTitle>Add Pre-IAP prospect</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <ApiErrorAlert error={create.error} />
            {([
              ["org_name", "Organisation name"], ["org_type", "Type"], ["address", "Address"], ["location", "Location"], ["city", "City"],
              ["contact_person", "Contact person"], ["designation", "Designation"], ["mobile", "Mobile"], ["email", "Email"],
              ["staff_strength", "Approximate staff strength"], ["initial_remarks", "Initial remarks"],
            ] as [keyof typeof EMPTY, string][]).map(([k, label]) => (
              <TextField key={k} size="small" label={label} value={form[k]} onChange={set(k)} error={!!fields[k]} helperText={fields[k]?.[0]} />
            ))}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAdding(false)}>Cancel</Button>
          <Button variant="contained" disabled={create.isPending} onClick={() => create.mutate()}>Save prospect</Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
