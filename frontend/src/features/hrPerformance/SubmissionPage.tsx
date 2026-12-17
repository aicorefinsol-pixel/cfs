import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider, MenuItem, Paper, Stack,
  Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText, formatBusinessDate } from "../../components/DateTimeText";
import { useAuth } from "../../app/AuthProvider";
import { hrPerformanceApi } from "./api";
import { averageAttendees, EVENT_LABEL, fileSize, leadToAppointment, monthLabel, STATE_LABEL, stateColor } from "./format";
import type { EvidenceKindValue, HrpEntry, HrpEntryInput, HrpRevision } from "./types";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);
const KIND_LABEL: Record<EvidenceKindValue, string> = { ATTENDANCE_SHEET: "Attendance sheet", LEAD_LIST: "Lead list", OTHER: "Other" };
const EMPTY: HrpEntryInput = { held_on: "", title: "", attendees: 0, qualified_leads: 0, appointments: 0, notes: "" };

/** One monthly submission. HR edits their own draft; Admin reviews and decides; the Boss reads.
 * The server decides every permission: the buttons below only follow can_edit / can_decide. */
export function SubmissionPage() {
  const { id } = useParams();
  const revisionId = Number(id);
  const qc = useQueryClient();
  const { user } = useAuth();
  const roles = (user?.roles ?? []) as readonly string[];
  const detail = useQuery({ queryKey: ["hrp-revision", revisionId], queryFn: () => hrPerformanceApi.revision(revisionId), enabled: Number.isFinite(revisionId) });
  const r = detail.data;
  const refresh = async (data?: HrpRevision) => {
    if (data) qc.setQueryData(["hrp-revision", revisionId], data);
    await qc.invalidateQueries({ queryKey: ["hrp-my-months"] });
    await qc.invalidateQueries({ queryKey: ["hrp-queue"] });
  };

  const [notes, setNotes] = useState("");
  useEffect(() => { if (r) setNotes(r.notes); }, [r?.id, r?.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const saveNotes = useMutation({ mutationFn: () => hrPerformanceApi.saveNotes(revisionId, notes, r!.version), onSuccess: refresh });

  const [editing, setEditing] = useState<{ entry: HrpEntry | null; form: HrpEntryInput } | null>(null);
  const saveEntry = useMutation({
    mutationFn: () => {
      const form = { ...editing!.form, expected_version: r!.version };
      return editing!.entry ? hrPerformanceApi.updateEntry(editing!.entry.id, form) : hrPerformanceApi.addEntry(revisionId, form);
    },
    onSuccess: async (data) => { setEditing(null); await refresh(data); },
  });
  const removeEntry = useMutation({ mutationFn: (entryId: number) => hrPerformanceApi.removeEntry(entryId, r!.version), onSuccess: refresh });

  const [kind, setKind] = useState<EvidenceKindValue>("ATTENDANCE_SHEET");
  const upload = useMutation({ mutationFn: (file: File) => hrPerformanceApi.addEvidence(revisionId, file, kind), onSuccess: refresh });
  const removeEvidence = useMutation({ mutationFn: (evidenceId: number) => hrPerformanceApi.removeEvidence(evidenceId, r!.version), onSuccess: refresh });
  const submit = useMutation({ mutationFn: () => hrPerformanceApi.submit(revisionId, r!.version), onSuccess: refresh });
  const withdraw = useMutation({ mutationFn: () => hrPerformanceApi.withdraw(revisionId), onSuccess: refresh });

  const [decision, setDecision] = useState<"APPROVE" | "REJECT" | null>(null);
  const [reason, setReason] = useState("");
  const decide = useMutation({
    mutationFn: () => hrPerformanceApi.decide(revisionId, decision!, reason),
    onSuccess: async (result) => { setDecision(null); setReason(""); await refresh(result.revision); },
  });
  const stale = decide.data && ["STALE_UNDER_REVIEW", "RECALCULATION_FAILED"].includes(decide.data.recalculation_state);

  if (detail.isLoading) return <Typography>Loading…</Typography>;
  if (detail.isError || !r) return <ApiErrorAlert error={detail.error} />;

  const live = r.entries.filter((e) => !e.removed);
  const files = r.evidence.filter((e) => !e.removed || roles.includes("Admin"));
  const errors = [saveNotes, saveEntry, removeEntry, upload, removeEvidence, submit, withdraw].find((m) => m.isError);

  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">{r.employee_name} · {monthLabel(r.year, r.month)}</Typography>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 1 }}>
          <Chip color={stateColor(r.state)} label={`Submission #${r.revision_no} · ${STATE_LABEL[r.state]}`} />
          {r.corrects_id && <Chip variant="outlined" label="Correction of an approved month" />}
        </Stack>
      </Box>

      {r.state === "DRAFT" && r.corrects_id && (
        <Alert severity="info">The approved figures stay in force until Admin approves this correction.</Alert>
      )}
      {r.state === "SUBMITTED" && <Alert severity="info">Waiting for Admin. This submission cannot be edited until Admin decides.</Alert>}
      {r.state === "REJECTED" && (
        <Alert severity="warning">Rejected: {[...r.events].reverse().find((e) => e.kind === "REJECTED")?.reason}. Open the month again to prepare a corrected submission.</Alert>
      )}
      {stale && <Alert severity="warning">{decide.data?.recalculation_message || "The month's KRA calculation needs to be refreshed by the Boss."}</Alert>}
      {errors && <ApiErrorAlert error={errors.error} />}

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" gutterBottom>Summary of listed IAPs</Typography>
        <Stack direction="row" spacing={4} flexWrap="wrap">
          <Typography>IAPs: <strong>{r.totals.iap_count}</strong></Typography>
          <Typography>Total attendees: <strong>{r.totals.attendees}</strong></Typography>
          <Typography>Average attendees: <strong>{averageAttendees(r.totals.attendees, r.totals.iap_count)}</strong></Typography>
          <Typography>Qualified leads: <strong>{r.totals.qualified_leads}</strong></Typography>
          <Typography>Appointments: <strong>{r.totals.appointments}</strong></Typography>
          <Typography>Lead to appointment: <strong>{leadToAppointment(r.totals.appointments, r.totals.qualified_leads)}</strong></Typography>
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          These are the figures as reported. Which IAPs qualify for scoring is decided by the Boss's configuration, not here.
        </Typography>
        {r.baseline_totals && r.state !== "APPROVED" && r.baseline_revision_id !== r.id && (
          <Typography variant="body2" sx={{ mt: 1 }}>
            Approved baseline in force: {r.baseline_totals.iap_count} IAPs, {r.baseline_totals.attendees} attendees,
            {" "}{r.baseline_totals.qualified_leads} qualified leads, {r.baseline_totals.appointments} appointments.
          </Typography>
        )}
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center">
          <Typography variant="h3" component="h2">IAPs</Typography>
          {r.can_edit && <Button variant="contained" size="small" onClick={() => { saveEntry.reset(); setEditing({ entry: null, form: { ...EMPTY, held_on: `${r.year}-${String(r.month).padStart(2, "0")}-01` } }); }}>Add IAP</Button>}
        </Stack>
        {live.length === 0 ? <Typography color="text.secondary" sx={{ mt: 1 }}>No IAP listed.</Typography> : (
          <Table size="small" aria-label="IAPs in this submission">
            <TableHead><TableRow>
              <TableCell>Date</TableCell><TableCell>IAP</TableCell><TableCell align="right">Attendees</TableCell>
              <TableCell align="right">Qualified leads</TableCell><TableCell align="right">Appointments</TableCell><TableCell />
            </TableRow></TableHead>
            <TableBody>
              {live.map((e) => (
                <TableRow key={e.id}>
                  <TableCell>{formatBusinessDate(e.held_on)}</TableCell><TableCell>{e.title}</TableCell>
                  <TableCell align="right">{e.attendees}</TableCell><TableCell align="right">{e.qualified_leads}</TableCell>
                  <TableCell align="right">{e.appointments}</TableCell>
                  <TableCell align="right">{r.can_edit && (<>
                    <Button size="small" onClick={() => { saveEntry.reset(); setEditing({ entry: e, form: { held_on: e.held_on, title: e.title, attendees: e.attendees, qualified_leads: e.qualified_leads, appointments: e.appointments, notes: e.notes } }); }}>Edit</Button>
                    <Button size="small" color="error" onClick={() => removeEntry.mutate(e.id)}>Remove</Button>
                  </>)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" gutterBottom>Evidence</Typography>
        {files.length === 0 && <Typography color="text.secondary">No file uploaded.</Typography>}
        <Stack spacing={0.5}>
          {files.map((f) => (
            <Stack key={f.id} direction="row" spacing={1} alignItems="center">
              <Typography sx={f.removed ? { textDecoration: "line-through" } : undefined}>
                <a href={hrPerformanceApi.evidenceUrl(f.id)}>{f.original_filename}</a> · {KIND_LABEL[f.kind]} · {fileSize(f.size_bytes)} · {f.uploaded_by}
              </Typography>
              {f.removed && <Chip size="small" label="Removed by HR" />}
              {r.can_edit && !f.removed && <Button size="small" color="error" onClick={() => removeEvidence.mutate(f.id)}>Remove</Button>}
            </Stack>
          ))}
        </Stack>
        {r.can_edit && (
          <Stack direction="row" spacing={1} sx={{ mt: 2 }} alignItems="center">
            <TextField select size="small" label="Type" value={kind} onChange={(e) => setKind(e.target.value as EvidenceKindValue)} sx={{ minWidth: 180 }}>
              {Object.entries(KIND_LABEL).map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
            </TextField>
            <Button component="label" variant="outlined" disabled={upload.isPending}>
              Upload file
              <input hidden type="file" accept=".pdf,.png,.jpg,.jpeg,.xlsx,.eml" aria-label="Upload evidence file"
                onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
            </Button>
            <Typography variant="body2" color="text.secondary">PDF, PNG, JPG, XLSX or EML, up to 10 MB. Files are private.</Typography>
          </Stack>
        )}
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" gutterBottom>Notes</Typography>
        {r.can_edit ? (
          <Stack spacing={1}>
            <TextField multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)} label="Notes for Admin"
              error={!!fieldErr(saveNotes.error, "notes") || !!fieldErr(submit.error, "notes")}
              helperText={fieldErr(saveNotes.error, "notes") ?? fieldErr(submit.error, "notes") ?? "If no IAP was held this month, say why."} />
            <Box><Button size="small" disabled={notes === r.notes || saveNotes.isPending} onClick={() => saveNotes.mutate()}>Save notes</Button></Box>
          </Stack>
        ) : <Typography sx={{ whiteSpace: "pre-wrap" }}>{r.notes || "—"}</Typography>}
      </Paper>

      <Stack direction="row" spacing={1}>
        {r.can_edit && <Button variant="contained" disabled={submit.isPending} onClick={() => submit.mutate()}>Submit for Admin verification</Button>}
        {r.can_edit && <Button color="error" disabled={withdraw.isPending} onClick={() => withdraw.mutate()}>Withdraw this draft</Button>}
        {r.can_decide && <Button variant="contained" onClick={() => { decide.reset(); setDecision("APPROVE"); }}>Approve</Button>}
        {r.can_decide && <Button color="error" onClick={() => { decide.reset(); setDecision("REJECT"); }}>Reject</Button>}
      </Stack>
      {fieldErr(submit.error, "evidence") && <Alert severity="error">{fieldErr(submit.error, "evidence")}</Alert>}

      <Divider />
      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" gutterBottom>History</Typography>
        <Stack spacing={0.5}>
          {r.events.map((e) => (
            <Typography key={e.id} variant="body2">
              <DateTimeText value={e.at} /> · {EVENT_LABEL[e.kind] ?? e.kind} · {e.actor}{e.reason ? ` · “${e.reason}”` : ""}
            </Typography>
          ))}
        </Stack>
        {r.revisions.length > 1 && (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            All submissions for this month: {r.revisions.map((x) => `#${x.revision_no} ${STATE_LABEL[x.state]}`).join(" · ")}
          </Typography>
        )}
      </Paper>

      <Dialog open={!!editing} onClose={() => setEditing(null)} fullWidth maxWidth="sm">
        <DialogTitle>{editing?.entry ? "Edit IAP" : "Add IAP"}</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField label="Date held" type="date" InputLabelProps={{ shrink: true }} value={editing?.form.held_on ?? ""}
              onChange={(e) => setEditing((s) => s && { ...s, form: { ...s.form, held_on: e.target.value } })}
              error={!!fieldErr(saveEntry.error, "held_on")} helperText={fieldErr(saveEntry.error, "held_on")} />
            <TextField label="IAP (company or group)" value={editing?.form.title ?? ""}
              onChange={(e) => setEditing((s) => s && { ...s, form: { ...s.form, title: e.target.value } })}
              error={!!fieldErr(saveEntry.error, "title")} helperText={fieldErr(saveEntry.error, "title")} />
            {(["attendees", "qualified_leads", "appointments"] as const).map((k) => (
              <TextField key={k} type="number" inputProps={{ min: 0 }}
                label={k === "attendees" ? "Attendees" : k === "qualified_leads" ? "Qualified leads" : "Appointments"}
                value={editing?.form[k] ?? 0}
                onChange={(e) => setEditing((s) => s && { ...s, form: { ...s.form, [k]: e.target.value === "" ? 0 : Number(e.target.value) } })}
                error={!!fieldErr(saveEntry.error, k)} helperText={fieldErr(saveEntry.error, k)} />
            ))}
            <TextField label="Notes (optional)" multiline value={editing?.form.notes ?? ""}
              onChange={(e) => setEditing((s) => s && { ...s, form: { ...s.form, notes: e.target.value } })} />
            {saveEntry.isError && !["held_on", "title", "attendees", "qualified_leads", "appointments"].some((k) => fieldErr(saveEntry.error, k)) && <ApiErrorAlert error={saveEntry.error} />}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setEditing(null)}>Cancel</Button>
          <Button variant="contained" disabled={saveEntry.isPending} onClick={() => saveEntry.mutate()}>Save</Button>
        </DialogActions>
      </Dialog>

      <Dialog open={!!decision} onClose={() => setDecision(null)} fullWidth maxWidth="sm">
        <DialogTitle>{decision === "APPROVE" ? "Approve this submission" : "Reject this submission"}</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <Typography>
              {decision === "APPROVE"
                ? "Once approved, these figures become the month's baseline for the KRA. A later correction needs your approval again."
                : "HR will see your reason and can prepare a corrected submission. The approved figures, if any, stay in force."}
            </Typography>
            <TextField label={decision === "REJECT" ? "Reason (required)" : "Remarks (optional)"} multiline minRows={2} value={reason}
              onChange={(e) => setReason(e.target.value)} error={!!fieldErr(decide.error, "reason")} helperText={fieldErr(decide.error, "reason")} />
            {decide.isError && !fieldErr(decide.error, "reason") && <ApiErrorAlert error={decide.error} />}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDecision(null)}>Cancel</Button>
          <Button variant="contained" color={decision === "REJECT" ? "error" : "primary"} disabled={decide.isPending} onClick={() => decide.mutate()}>
            {decision === "APPROVE" ? "Approve" : "Reject"}
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
