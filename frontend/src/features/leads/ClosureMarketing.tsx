import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Paper, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { PERM, type ClosureRecord, type LeadDetail } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useClosureQueue, useDecideClosure } from "./queries";

const STATUS_LABEL = { PENDING: "Pending", APPROVED: "Approved", REJECTED: "Rejected" } as const;

function DecisionDialog({ lead, decision, onClose }: { lead: LeadDetail; decision: "APPROVE" | "REJECT"; onClose: () => void }) {
  const decide = useDecideClosure(lead.id);
  const [note, setNote] = useState("");
  const noteError = decide.error instanceof ApiError ? decide.error.fields?.note?.join(" ") : undefined;
  const reject = decision === "REJECT";
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>{reject ? "Reject Not Interested request" : "Approve and close this lead"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {!reject && <Alert severity="warning">Approving closes the lead permanently. It cannot be reopened.</Alert>}
          <TextField size="small" multiline minRows={2} required={reject} label={reject ? "Decision note (required)" : "Decision note (optional)"}
            value={note} onChange={(e) => setNote(e.target.value)} error={!!noteError} helperText={noteError} />
          {!noteError && <ApiErrorAlert error={decide.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color={reject ? "warning" : "primary"} disabled={decide.isPending || (reject && !note.trim())}
          onClick={() => decide.mutate({ decision, version: lead.version, note }, { onSuccess: onClose })}>
          {reject ? "Reject request" : "Approve and close"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function Row({ r }: { r: ClosureRecord }) {
  return (
    <li>
      <strong>{STATUS_LABEL[r.status]}</strong> · requested by {r.requested_by} on <DateTimeText value={r.requested_at} />
      <Typography variant="body2">Reason: {r.reason}</Typography>
      {r.decided_by && (
        <Typography variant="body2" color="text.secondary">
          Decided by {r.decided_by} on <DateTimeText value={r.decided_at} />{r.decision_note ? ` — ${r.decision_note}` : ""}
        </Typography>
      )}
    </li>
  );
}

/** Closure request history on the Marketing/Admin lead page. Only a holder of decide_closure sees the buttons. */
export function ClosureSection({ lead, terminal }: { lead: LeadDetail; terminal: boolean }) {
  const { hasPerm } = useAuth();
  const [deciding, setDeciding] = useState<"APPROVE" | "REJECT" | null>(null);
  const requests = lead.closure_requests ?? [];
  const pending = requests.find((r) => r.status === "PENDING");
  if (requests.length === 0) return null;
  return (
    <Paper component="section" sx={{ p: 2 }} aria-label="Not Interested requests">
      <Typography variant="h3" component="h2">Not Interested requests</Typography>
      {pending && <Alert severity="info" sx={{ my: 1 }}>A request is pending your decision.</Alert>}
      <Stack component="ol" spacing={1} sx={{ m: 0, pl: 3 }}>{requests.map((r) => <Row key={r.id} r={r} />)}</Stack>
      {pending && !terminal && hasPerm(PERM.decideLeadClosure) && (
        <Stack direction="row" spacing={1} sx={{ mt: 2 }}>
          <Button variant="contained" onClick={() => setDeciding("APPROVE")}>Approve and close</Button>
          <Button variant="outlined" color="warning" onClick={() => setDeciding("REJECT")}>Reject</Button>
        </Stack>
      )}
      {deciding && <DecisionDialog lead={lead} decision={deciding} onClose={() => setDeciding(null)} />}
    </Paper>
  );
}

/** Pending requests across all leads, on the Leads page. Read-only list that links to the lead. */
export function ClosureQueue() {
  const q = useClosureQueue();
  const navigate = useNavigate();
  return (
    <Paper component="section" sx={{ p: 2 }} aria-label="Pending Not Interested requests">
      <Typography variant="h3" component="h2">Pending Not Interested requests ({q.data?.count ?? 0})</Typography>
      {q.isError && <ApiErrorAlert error={q.error} />}
      {q.data && q.data.results.length === 0 && <Typography color="text.secondary">No pending requests.</Typography>}
      <Stack component="ul" spacing={1} sx={{ m: 0, pl: 2, listStyle: "none" }}>
        {(q.data?.results ?? []).map((i) => (
          <li key={i.request_id}>
            <Stack direction="row" spacing={2} sx={{ alignItems: "center", justifyContent: "space-between" }}>
              <span><strong>{i.ref}</strong> · {i.name} · RM {i.assigned_rm_name ?? "—"} · <DateTimeText value={i.requested_at} /> — {i.reason}</span>
              <Button size="small" onClick={() => navigate(`/leads/${i.lead_id}`)} aria-label={`Review ${i.ref}`}>Review</Button>
            </Stack>
          </li>
        ))}
      </Stack>
    </Paper>
  );
}
