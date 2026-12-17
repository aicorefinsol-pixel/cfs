/** Portfolio Package 3: cancellation requests for Operations tasks. An active, authorized, uninvolved Admin approves or
 * rejects each request with a mandatory note. The Admin never executes or reviews anything. */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { portfolioChangesApi, type CancellationItem } from "./changesApi";
import { changesKeys } from "./changesQueries";
import { AccessGate } from "./opsShared";

function DecideDialog({ item, approve, onClose }: { item: CancellationItem; approve: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [missing, setMissing] = useState(false);
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.decideCancellation(item.id, { version: item.version, approve, note: note.trim() }),
    onSuccess: () => { onClose(); return qc.invalidateQueries({ queryKey: ["portfolio-changes"] }); },
  });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="cancel-decision-title">
      <DialogTitle id="cancel-decision-title">{approve ? "Approve cancellation" : "Reject cancellation"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Alert severity="info">
            {approve ? "Approving cancels the task. It is kept with its full history and can be retried by the RM as a new recommendation."
              : "Rejecting keeps the task pending, so Operations can execute it."}
          </Alert>
          <TextField label="Decision note" value={note} onChange={(e) => setNote(e.target.value)} multiline minRows={2}
            error={missing && !note.trim()} helperText={missing && !note.trim() ? "A note is required." : undefined} />
          <ApiErrorAlert error={run.error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color={approve ? "primary" : "warning"} disabled={run.isPending}
          onClick={() => { if (!note.trim()) setMissing(true); else run.mutate(); }}>
          {approve ? "Confirm approve" : "Confirm reject"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function List() {
  const [status, setStatus] = useState("PENDING");
  const [deciding, setDeciding] = useState<{ item: CancellationItem; approve: boolean } | null>(null);
  const query = useQuery({ queryKey: changesKeys.cancellations(status), queryFn: () => portfolioChangesApi.cancellations(status) });
  const rows = query.data?.results ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Cancellation requests</Typography>
      <Typography variant="body2" color="text.secondary">Operations raises these for tasks that should not be executed. Decide each with a note; the task is kept with its history.</Typography>
      <TextField select size="small" label="Request status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ maxWidth: 220 }}>
        <MenuItem value="PENDING">Pending</MenuItem><MenuItem value="APPROVED">Approved</MenuItem><MenuItem value="REJECTED">Rejected</MenuItem>
      </TextField>
      <ApiErrorAlert error={query.error} />
      {query.isPending && <Typography>Loading…</Typography>}
      {query.data && rows.length === 0 && <Alert severity="info">No cancellation requests in this list.</Alert>}
      {rows.length > 0 && (
        <Table size="small" aria-label="Cancellation requests">
          <TableHead><TableRow><TableCell>Client</TableCell><TableCell>Task</TableCell><TableCell>Requested</TableCell><TableCell>Reason</TableCell><TableCell>Outcome</TableCell></TableRow></TableHead>
          <TableBody>{rows.map((c) => (
            <TableRow key={c.id}>
              <TableCell>{c.task.client.name} <Typography component="span" variant="caption">{c.task.client.client_code}</Typography></TableCell>
              <TableCell>
                {c.task.area_label}
                {c.task.action_label ? ` — ${c.task.action_label}` : ""}{c.task.product_display ? ` — ${c.task.product_display}` : ""}
              </TableCell>
              <TableCell>{c.requested_by_name}, {c.requested_at.slice(0, 10)}</TableCell>
              <TableCell>{c.reason}</TableCell>
              <TableCell>
                {c.status !== "PENDING"
                  ? <>{c.status === "APPROVED" ? "Approved" : "Rejected"} by {c.decided_by_name} — {c.decision_note}</>
                  : c.can_decide
                    ? (
                      <Stack direction="row" spacing={1}>
                        <Button size="small" variant="contained" aria-label={`Approve cancellation ${c.id}`} onClick={() => setDeciding({ item: c, approve: true })}>Approve</Button>
                        <Button size="small" variant="outlined" color="warning" aria-label={`Reject cancellation ${c.id}`} onClick={() => setDeciding({ item: c, approve: false })}>Reject</Button>
                      </Stack>
                    )
                    : <Alert severity="info" icon={false}>You cannot decide this request: you raised it or you were involved in this task.</Alert>}
              </TableCell>
            </TableRow>
          ))}</TableBody>
        </Table>
      )}
      {deciding && <DecideDialog item={deciding.item} approve={deciding.approve} onClose={() => setDeciding(null)} />}
    </Stack>
  );
}

export function CancellationsPage() {
  return <AccessGate flag={(a) => a.can_decide_cancellations === true}>{() => <List />}</AccessGate>;
}
