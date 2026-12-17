import {
  Alert, Button, Chip, Divider, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hiringApi } from "./api";
import { SlaChip } from "./SlaChip";
import type { Requirement } from "./types";

const when = (v: string | null) => (v ? new Date(v).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) : "—");

function TextAction({ label, button, min = 5, onSubmit, pending, color }: {
  label: string; button: string; min?: number; onSubmit: (text: string) => void; pending: boolean; color?: "error" | "primary";
}) {
  const [text, setText] = useState("");
  return (
    <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
      <TextField size="small" fullWidth label={label} value={text} onChange={(e) => setText(e.target.value)} />
      <Button variant="outlined" color={color ?? "primary"} disabled={pending || text.trim().length < min}
        onClick={() => { onSubmit(text.trim()); setText(""); }}>{button}</Button>
    </Stack>
  );
}

export function RequirementPage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["hiring-req", id], queryFn: () => hiringApi.get(id), enabled: Number.isFinite(id) });
  const options = useQuery({ queryKey: ["hiring-options"], queryFn: hiringApi.options, enabled: !!q.data?.abilities?.can_manage });
  const [note, setNote] = useState("");
  const [count, setCount] = useState("1");
  const [newOwner, setNewOwner] = useState("");
  const done = () => { qc.invalidateQueries({ queryKey: ["hiring-req", id] }); qc.invalidateQueries({ queryKey: ["hiring-list"] }); qc.invalidateQueries({ queryKey: ["hiring-holds"] }); };
  const m = <T,>(fn: (v: T) => Promise<Requirement>) => useMutation({ mutationFn: fn, onSuccess: done }); // eslint-disable-line react-hooks/rules-of-hooks
  const upload = m((f: File) => hiringApi.upload(id, f));
  const complete = m((stage: string) => hiringApi.completeStage(id, stage, note));
  const progress = m((t: string) => hiringApi.progress(id, t));
  const close = m((c: number) => hiringApi.close(id, c, note));
  const hold = m((t: string) => hiringApi.requestHold(id, t));
  const reason = m((t: string) => hiringApi.overdueReason(id, t));
  const respond = m((t: string) => hiringApi.reviewResponse(id, t));
  const reassign = m((o: number) => hiringApi.reassign(id, o, "Reassigned by Admin"));
  const cancel = m((t: string) => hiringApi.cancel(id, t));
  const endHold = m((hid: number) => hiringApi.endHold(hid));
  const decide = m((v: { id: number; d: "APPROVE" | "REJECT" }) => hiringApi.decideHold(v.id, v.d, v.d === "REJECT" ? "Not approved by Admin" : ""));

  if (q.isLoading) return <Typography>Loading requirement…</Typography>;
  if (!q.data) return <ApiErrorAlert error={q.error} />;
  const r = q.data;
  const can = r.abilities?.can_work && r.status === "ACTIVE" && r.sla.state !== "ON_HOLD";
  const admin = !!r.abilities?.can_manage;
  const stage = r.current_stage;
  const stageEvidence = (r.evidence ?? []).filter((e) => e.stage === stage);
  const openHold = (r.holds ?? []).find((h) => h.status === "REQUESTED" || h.status === "APPROVED");
  const err = [upload, complete, progress, close, hold, reason, respond, reassign, cancel, endHold, decide].map((x) => x.error).find(Boolean);
  const review = r.overdue_reason;
  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={2} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="h2" component="h1">{r.ref} · {r.title}</Typography>
        <SlaChip sla={r.sla} />
        <Chip size="small" label={r.status === "ACTIVE" ? "In progress" : r.status === "COMPLETED" ? "Completed" : "Cancelled"} />
      </Stack>
      <ApiErrorAlert error={err ?? q.error} />
      <Paper sx={{ p: 2 }}>
        <Typography>{r.department.name} · {r.vacancies} vacancy(ies) · HR owner {r.hr_owner.name} · started {when(r.initiated_at)} by {r.initiated_by}</Typography>
        <Typography>Deadline {when(r.sla.due_at)}{r.sla.due_at !== r.sla.original_due_at ? ` (original ${when(r.sla.original_due_at)})` : ""}</Typography>
        {r.jd_details && <Typography color="text.secondary" sx={{ mt: 1 }}>{r.jd_details}</Typography>}
        {r.status === "CANCELLED" && <Alert severity="warning" sx={{ mt: 1 }}>Cancelled: {r.cancel_reason}</Alert>}
      </Paper>

      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Stages</Typography>
        <Table size="small" aria-label="Stages">
          <TableHead><TableRow><TableCell>Stage</TableCell><TableCell>Weight</TableCell><TableCell>Done by</TableCell><TableCell>Completed</TableCell><TableCell>Evidence</TableCell></TableRow></TableHead>
          <TableBody>
            {r.stages.map((s) => (
              <TableRow key={s.stage} selected={s.stage === stage}>
                <TableCell>{s.label}</TableCell><TableCell>{s.weight}</TableCell>
                <TableCell>{s.completed_by?.name ?? "—"}</TableCell><TableCell>{when(s.completed_at)}</TableCell><TableCell>{s.evidence_count}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        {r.positions_closed > 0 && <Typography sx={{ mt: 1 }}>Positions closed: {r.positions_closed} of {r.vacancies}</Typography>}
      </Paper>

      {can && stage && (
        <Paper sx={{ p: 2 }}>
          <Stack spacing={2}>
            <Typography variant="h3" component="h2">Current stage: {r.stages.find((s) => s.stage === stage)?.label}</Typography>
            <Button variant="outlined" component="label" disabled={upload.isPending}>
              Upload evidence (PDF, image, Excel or email)
              <input hidden type="file" aria-label="Upload evidence" onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
            </Button>
            {stageEvidence.map((e) => <a key={e.id} href={hiringApi.evidenceUrl(e.id)}>{e.filename}</a>)}
            {stage === "INTERVIEW" && <TextAction label="Interview progress note" button="Record progress" pending={progress.isPending} onSubmit={(t) => progress.mutate(t)} />}
            <TextField size="small" label="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            {stage !== "CLOSE" ? (
              <Button variant="contained" disabled={stageEvidence.length === 0 || complete.isPending} onClick={() => complete.mutate(stage)}>
                Complete {r.stages.find((s) => s.stage === stage)?.label}
              </Button>
            ) : (
              <Stack direction="row" spacing={1}>
                <TextField size="small" type="number" label="Positions closed now" value={count} onChange={(e) => setCount(e.target.value)} slotProps={{ htmlInput: { min: 1, max: r.vacancies - r.positions_closed } }} />
                <Button variant="contained" disabled={stageEvidence.length === 0 || close.isPending} onClick={() => close.mutate(Number(count))}>Record closure</Button>
              </Stack>
            )}
            {stageEvidence.length === 0 && <Typography variant="body2" color="text.secondary">Evidence is required before a stage can be completed.</Typography>}
          </Stack>
        </Paper>
      )}

      {r.abilities?.can_work && r.status === "ACTIVE" && !openHold && r.sla.state === "RUNNING" && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Request an SLA hold</Typography>
          <TextAction label="Reason for the hold" button="Request hold" pending={hold.isPending} onSubmit={(t) => hold.mutate(t)} />
        </Paper>
      )}
      {r.abilities?.can_work && r.sla.reason_required && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Overdue reason required</Typography>
          <TextAction label="Why was this late?" button="Submit reason" pending={reason.isPending} onSubmit={(t) => reason.mutate(t)} />
        </Paper>
      )}
      {review && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="h3" component="h2">Overdue reason</Typography>
          <Typography>{review.reason}</Typography>
          <Typography color="text.secondary">Review: {review.review_status ?? "pending"}{review.admin_comment ? ` — ${review.admin_comment}` : ""}</Typography>
          {r.abilities?.can_work && (review.review_status === "REJECTED" || review.review_status === "CLARIFICATION_REQUIRED") && (
            <TextAction label="Your response to Admin" button="Respond" pending={respond.isPending} onSubmit={(t) => respond.mutate(t)} />
          )}
        </Paper>
      )}

      {(r.holds ?? []).length > 0 && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="h3" component="h2" sx={{ mb: 1 }}>SLA holds</Typography>
          {(r.holds ?? []).map((h) => (
            <Stack key={h.id} direction="row" spacing={2} sx={{ alignItems: "center", mb: 1 }}>
              <Chip size="small" label={h.status} />
              <Typography sx={{ flex: 1 }}>{h.requested_by}: {h.request_reason}{h.decision_reason ? ` → ${h.decision_reason}` : ""}{h.extended_by_seconds != null ? ` (deadline extended by ${Math.round(h.extended_by_seconds / 3600)}h of working time)` : ""}</Typography>
              {admin && h.status === "REQUESTED" && <><Button size="small" variant="contained" onClick={() => decide.mutate({ id: h.id, d: "APPROVE" })}>Approve hold</Button><Button size="small" color="error" onClick={() => decide.mutate({ id: h.id, d: "REJECT" })}>Reject</Button></>}
              {admin && h.status === "APPROVED" && <Button size="small" variant="contained" onClick={() => endHold.mutate(h.id)}>End hold</Button>}
            </Stack>
          ))}
        </Paper>
      )}

      {admin && r.status === "ACTIVE" && (
        <Paper sx={{ p: 2 }}>
          <Stack spacing={2}>
            <Typography variant="h3" component="h2">Admin actions</Typography>
            <Stack direction="row" spacing={1}>
              <TextField select size="small" label="Reassign to" value={newOwner} onChange={(e) => setNewOwner(e.target.value)} sx={{ minWidth: 220 }}>
                {(options.data?.hr_employees ?? []).filter((e) => e.id !== r.hr_owner.id).map((e) => <MenuItem key={e.id} value={String(e.id)}>{e.name}</MenuItem>)}
              </TextField>
              <Button variant="outlined" disabled={!newOwner || reassign.isPending} onClick={() => reassign.mutate(Number(newOwner))}>Reassign</Button>
            </Stack>
            <Divider />
            <TextAction label="Reason for cancelling" button="Cancel requirement" color="error" pending={cancel.isPending} onSubmit={(t) => cancel.mutate(t)} />
          </Stack>
        </Paper>
      )}

      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>History</Typography>
        {(r.events ?? []).map((e, i) => <Typography key={i} variant="body2">{when(e.at)} · {e.kind.replaceAll("_", " ").toLowerCase()} · {e.actor}</Typography>)}
      </Paper>
    </Stack>
  );
}
