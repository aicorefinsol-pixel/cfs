import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Pagination, Paper, Stack, Table, TableBody,
  TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { fmtDuration } from "../hrHiring/SlaChip";
import { useAuth } from "../../app/AuthProvider";
import { reviewApi, SOURCES, sourceLabel, STATUSES, type ReviewRow } from "./api";

const when = (v: string | null) => (v ? new Date(v).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) : "—");

function CaseDialog({ row, canReview, onClose }: { row: ReviewRow; canReview: boolean; onClose: () => void }) {
  const isAdmin = !!useAuth().user?.roles?.includes("Admin");
  const qc = useQueryClient();
  const detail = useQuery({ queryKey: ["reason-case", row.ref], queryFn: () => reviewApi.get(row.ref) });
  const [comment, setComment] = useState("");
  const act = useMutation({
    mutationFn: (decision: string) => reviewApi.review(row.ref, decision, comment),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["reason-queue"] }); qc.invalidateQueries({ queryKey: ["reason-case", row.ref] }); setComment(""); },
  });
  const d = detail.data ?? row;
  const open = d.review_status === "PENDING_REVIEW" && !!d.reason;
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-label="Overdue reason case">
      <DialogTitle>{sourceLabel(d.source, isAdmin)} · {d.related}</DialogTitle>
      <DialogContent>
        <Stack spacing={1.5} sx={{ mt: 1 }}>
          <ApiErrorAlert error={detail.error ?? act.error} />
          <Typography>{d.stage_label} · {d.employee?.name ?? "—"} ({d.employee?.department ?? "—"})</Typography>
          <Typography>Original deadline {when(d.original_due_at)} · completed {when(d.completed_at)} · overdue {d.overdue_seconds == null ? "—" : fmtDuration(d.overdue_seconds)}</Typography>
          <Paper variant="outlined" sx={{ p: 1.5 }}><Typography>{d.reason ?? "No reason has been submitted yet."}</Typography>
            {d.reason_submitted_at && <Typography variant="body2" color="text.secondary">Submitted {when(d.reason_submitted_at)}</Typography>}</Paper>
          {detail.data?.log.map((l, i) => <Typography key={i} variant="body2">{when(l.at)} · {l.by} · {l.kind.replaceAll("_", " ").toLowerCase()}{l.comment ? `: ${l.comment}` : ""}</Typography>)}
          {canReview && open && (
            <>
              <TextField label="Comment (required to reject or ask for clarification)" value={comment} onChange={(e) => setComment(e.target.value)} multiline minRows={2} />
              <Stack direction="row" spacing={1}>
                <Button variant="contained" disabled={act.isPending} onClick={() => act.mutate("ACCEPT")}>Accept</Button>
                <Button color="error" disabled={act.isPending || comment.trim().length < 3} onClick={() => act.mutate("REJECT")}>Reject</Button>
                <Button disabled={act.isPending || comment.trim().length < 3} onClick={() => act.mutate("REQUEST_CLARIFICATION")}>Request clarification</Button>
              </Stack>
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

/** Admin SLA Reason Review Center: CFS, Insurance and Loan leads and HR Hiring in one queue. Admin reviews; the Boss
 * reads; HR sees only their own. The server decides all of it (read_only / can_review come from the API). */
export function ReasonReviewPage() {
  const isAdmin = !!useAuth().user?.roles?.includes("Admin");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<ReviewRow | null>(null);
  const q = useQuery({
    queryKey: ["reason-queue", source, status, page],
    queryFn: () => reviewApi.queue({ source: source || undefined, status: status || undefined, page, page_size: 20 }),
  });
  const pages = q.data ? Math.max(1, Math.ceil(q.data.count / q.data.page_size)) : 1;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">SLA reason review</Typography>
      {q.data?.read_only && <Alert severity="info">Read-only. Only Admin can accept, reject or ask for clarification.</Alert>}
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
        <TextField select size="small" label="Source" value={source} onChange={(e) => { setSource(e.target.value); setPage(1); }} sx={{ minWidth: 180 }}>
          <MenuItem value="">All sources</MenuItem>
          {Object.keys(SOURCES).map((k) => <MenuItem key={k} value={k}>{sourceLabel(k, isAdmin)}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Review status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} sx={{ minWidth: 200 }}>
          <MenuItem value="">All statuses</MenuItem>
          {Object.entries(STATUSES).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
        </TextField>
      </Stack>
      <ApiErrorAlert error={q.error} />
      {q.isLoading && <Typography>Loading cases…</Typography>}
      {q.data && q.data.results.length === 0 && <Typography color="text.secondary">No overdue cases match.</Typography>}
      {q.data && q.data.results.length > 0 && (
        <Paper sx={{ p: 1, overflowX: "auto" }}>
          <Table size="small" aria-label="Overdue reasons">
            <TableHead>
              <TableRow>
                <TableCell>Source</TableCell><TableCell>Employee</TableCell><TableCell>Case</TableCell><TableCell>SLA stage</TableCell><TableCell>Original due</TableCell>
                <TableCell>Overdue</TableCell><TableCell>Reason</TableCell><TableCell>Status</TableCell><TableCell>Reviewer</TableCell><TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {q.data.results.map((r) => (
                <TableRow key={r.ref} hover>
                  <TableCell>{sourceLabel(r.source, isAdmin)}</TableCell>
                  <TableCell>{r.employee?.name ?? "—"}<br /><small>{r.employee?.department}</small></TableCell>
                  <TableCell>{r.related}</TableCell><TableCell>{r.stage_label}</TableCell><TableCell>{when(r.original_due_at)}</TableCell>
                  <TableCell>{r.overdue_seconds == null ? "—" : fmtDuration(r.overdue_seconds)}</TableCell>
                  <TableCell sx={{ maxWidth: 260 }}>{r.reason ?? "—"}<br /><small>{when(r.reason_submitted_at)}</small></TableCell>
                  <TableCell><Chip size="small" label={STATUSES[r.review_status] ?? r.review_status} /></TableCell>
                  <TableCell>{r.reviewed_by ?? "—"}<br /><small>{when(r.reviewed_at)}</small></TableCell>
                  <TableCell><Button size="small" onClick={() => setOpen(r)}>{q.data.can_review && r.review_status === "PENDING_REVIEW" ? "Review" : "Open"}</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Paper>
      )}
      {pages > 1 && <Pagination count={pages} page={page} onChange={(_, p) => setPage(p)} />}
      {open && <CaseDialog row={open} canReview={!!q.data?.can_review} onClose={() => setOpen(null)} />}
    </Stack>
  );
}
