import { Alert, Button, Card, CardContent, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { completionReviewsApi } from "../../api/endpoints";
import type { CompletionReview } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";

/** D-32: completion reviews waiting for this manager (the server decides who may decide). */
export function CompletionReviewsPage() {
  const qc = useQueryClient();
  const queue = useQuery({ queryKey: ["completion-reviews"], queryFn: completionReviewsApi.queue });
  const [deciding, setDeciding] = useState<{ review: CompletionReview; decision: "APPROVED" | "REJECTED" } | null>(null);
  const [note, setNote] = useState("");
  const decide = useMutation({
    mutationFn: () => completionReviewsApi.decide(deciding!.review.id, deciding!.decision, note.trim()),
    onSuccess: async () => { setDeciding(null); setNote(""); await qc.invalidateQueries({ queryKey: ["completion-reviews"] }); },
  });
  const rows = queue.data ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Completion reviews</Typography>
      <Typography color="text.secondary">
        Employees who did the work but did not record it in time ask for the real completion time. Approving completes the
        task at that time; a finalized KRA month never changes by itself.
      </Typography>
      {queue.isError && <ApiErrorAlert error={queue.error} />}
      {!queue.isLoading && rows.length === 0 && <Alert severity="info">No completion reviews are waiting for you.</Alert>}
      {rows.map((r) => (
        <Card key={r.id} variant="outlined" component="section" aria-label={`Review ${r.id}`}>
          <CardContent>
            <Typography variant="subtitle1">
              {r.task_id ? <RouterLink to={`/tasks/${r.task_id}`}>{r.task_title}</RouterLink> : r.task_title}
            </Typography>
            <Typography variant="body2">Requested by {r.requested_by?.full_name || r.requested_by?.email} on <DateTimeText value={r.requested_at} /></Typography>
            <Typography variant="body2">Claimed completion: <strong><DateTimeText value={r.claimed_completed_at} /> IST</strong></Typography>
            <Typography variant="body2">Reason: {r.reason}</Typography>
            <Typography variant="body2"><strong>Work completed:</strong> {r.work_completed}</Typography>
            <Typography variant="body2"><strong>Outcome / result:</strong> {r.outcome}</Typography>
            <Typography variant="body2"><strong>Remarks / next action:</strong> {r.remarks}</Typography>
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              <Button variant="contained" onClick={() => setDeciding({ review: r, decision: "APPROVED" })}>Approve</Button>
              <Button variant="outlined" color="warning" onClick={() => setDeciding({ review: r, decision: "REJECTED" })}>Reject</Button>
            </Stack>
          </CardContent>
        </Card>
      ))}
      <Dialog open={!!deciding} onClose={() => setDeciding(null)} fullWidth maxWidth="xs">
        <DialogTitle>{deciding?.decision === "APPROVED" ? "Approve completion" : "Reject request"}</DialogTitle>
        <DialogContent>
          <TextField fullWidth multiline sx={{ mt: 1 }} label={deciding?.decision === "REJECTED" ? "Reason for rejecting" : "Note (optional)"}
            required={deciding?.decision === "REJECTED"} value={note} onChange={(e) => setNote(e.target.value)} />
          <ApiErrorAlert error={decide.error} />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeciding(null)}>Back</Button>
          <Button variant="contained" disabled={decide.isPending || (deciding?.decision === "REJECTED" && !note.trim())} onClick={() => decide.mutate()}>Confirm</Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
