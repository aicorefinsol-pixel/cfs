/** Ending an approved per-employee KPI target needs a request: a requester (configure_kpis) gives a last
 * effective date and a reason; a DIFFERENT approver (approve_kpi_config) approves or rejects it with a
 * note; the requester may withdraw it while pending. The backend is authoritative on who may do what;
 * hiding the buttons on one's own request is only usability. */
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Paper, Stack, Table, TableBody, TableCell,
  TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import { PERM, type KpiCfgTargetOverride, type KpiCfgTargetOverrideEndRequest } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";
import { cfgApi, cfgErrors, useCfgMutation } from "./api";

type Request = KpiCfgTargetOverrideEndRequest;

const END_REQUEST_STATUS: Record<Request["status"], { label: string; color: "warning" | "success" | "error" | "default" }> = {
  PROPOSED: { label: "Pending approval", color: "warning" },
  APPROVED: { label: "Approved", color: "success" },
  REJECTED: { label: "Rejected", color: "error" },
  WITHDRAWN: { label: "Withdrawn", color: "default" },
};

export function EndRequestsTable({ requests, error }: { requests: Request[]; error: unknown }) {
  const { hasPerm, user } = useAuth();
  const canApprove = hasPerm(PERM.approveKpiConfig);
  const [deciding, setDeciding] = useState<{ row: Request; decision: "APPROVED" | "REJECTED" } | null>(null);
  const [withdrawing, setWithdrawing] = useState<Request | null>(null);
  return (
    <Stack spacing={1} aria-label="Target override end requests">
      <Typography variant="subtitle1" component="h3">End requests</Typography>
      <Typography variant="body2" color="text.secondary">
        Ending an approved target needs a request that a different approver approves. The target keeps applying until then.
      </Typography>
      <ApiErrorAlert error={error} />
      <Paper>
        <Table size="small" aria-label="Target override end requests table">
          <TableHead>
            <TableRow>
              <TableCell>Employee</TableCell><TableCell>KPI</TableCell><TableCell>Last day</TableCell><TableCell>Reason</TableCell>
              <TableCell>Requested by</TableCell><TableCell>Status</TableCell><TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {requests.length === 0 && <TableRow><TableCell colSpan={7}>No end requests.</TableCell></TableRow>}
            {requests.map((r) => {
              const st = END_REQUEST_STATUS[r.status] ?? { label: r.status, color: "default" as const };
              const own = r.requested_by === user?.id;
              return (
                <TableRow key={r.id}>
                  <TableCell>{r.employee.full_name}</TableCell>
                  <TableCell>{r.kpi.code} · {r.kpi.name}</TableCell>
                  <TableCell>{formatBusinessDate(r.last_day)}</TableCell>
                  <TableCell>{r.reason}</TableCell>
                  <TableCell>{own ? "You" : `User ${r.requested_by}`}</TableCell>
                  <TableCell>
                    <Chip size="small" label={st.label} color={st.color}
                      variant={r.status === "PROPOSED" || r.status === "APPROVED" ? "filled" : "outlined"} />
                    {r.decision_note && <Typography variant="caption" component="div" color="text.secondary">Decision note: {r.decision_note}</Typography>}
                    {r.withdrawal_reason && <Typography variant="caption" component="div" color="text.secondary">Withdrawal reason: {r.withdrawal_reason}</Typography>}
                  </TableCell>
                  <TableCell>
                    {r.status === "PROPOSED" && (
                      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                        {canApprove && !own && (
                          <>
                            <Button size="small" onClick={() => setDeciding({ row: r, decision: "APPROVED" })}
                              aria-label={`Approve end request for ${r.employee.full_name} ${r.kpi.code}`}>Approve</Button>
                            <Button size="small" color="error" onClick={() => setDeciding({ row: r, decision: "REJECTED" })}
                              aria-label={`Reject end request for ${r.employee.full_name} ${r.kpi.code}`}>Reject</Button>
                          </>
                        )}
                        {canApprove && own && <Typography variant="caption" color="text.secondary">Another approver must decide</Typography>}
                        {own && (
                          <Button size="small" onClick={() => setWithdrawing(r)}
                            aria-label={`Withdraw end request for ${r.employee.full_name} ${r.kpi.code}`}>Withdraw</Button>
                        )}
                      </Stack>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Paper>
      <DecideEndRequestDialog pending={deciding} onClose={() => setDeciding(null)} />
      <WithdrawEndRequestDialog row={withdrawing} onClose={() => setWithdrawing(null)} />
    </Stack>
  );
}

export function RequestEndDialog({ row, onClose }: { row: KpiCfgTargetOverride | null; onClose: () => void }) {
  const [lastDay, setLastDay] = useState("");
  const [reason, setReason] = useState("");
  const save = useCfgMutation(() => cfgApi.requestTargetOverrideEnd(
    (row as KpiCfgTargetOverride).id, { last_day: lastDay, reason: reason.trim() },
  ), () => onClose());
  useEffect(() => { if (row) { setLastDay(""); setReason(""); save.reset(); } }, [row?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const errors = cfgErrors(save.error);
  return (
    <Dialog open={!!row} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="request-end-title">
      <DialogTitle id="request-end-title">
        {row ? `Request end of the ${row.kpi.code} target for ${row.employee.full_name} (needs a separate approver)` : ""}
      </DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {save.error instanceof ApiError && !errors.last_day && !errors.reason && <Alert severity="error">{save.error.message}</Alert>}
          <Alert severity="info">The target keeps applying until a different approver approves this request.</Alert>
          <TextField size="small" type="date" label="Last effective date" value={lastDay} onChange={(e) => setLastDay(e.target.value)}
            InputLabelProps={{ shrink: true }} error={!!errors.last_day} helperText={errors.last_day} />
          <TextField size="small" label="Reason for ending" value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2}
            error={!!errors.reason} helperText={errors.reason ?? "Required."} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!lastDay || !reason.trim() || save.isPending} onClick={() => save.mutate()}>Submit request</Button>
      </DialogActions>
    </Dialog>
  );
}

function DecideEndRequestDialog({ pending, onClose }: {
  pending: { row: Request; decision: "APPROVED" | "REJECTED" } | null; onClose: () => void;
}) {
  const [note, setNote] = useState("");
  const save = useCfgMutation(() => cfgApi.decideEndRequest(
    (pending as { row: Request }).row.id, { decision: pending!.decision, note: note.trim() },
  ), () => onClose());
  useEffect(() => { if (pending) { setNote(""); save.reset(); } }, [pending?.row.id, pending?.decision]); // eslint-disable-line react-hooks/exhaustive-deps
  const errors = cfgErrors(save.error);
  const reject = pending?.decision === "REJECTED";
  const row = pending?.row;
  return (
    <Dialog open={!!pending} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="decide-end-title">
      <DialogTitle id="decide-end-title">
        {row ? `${reject ? "Reject" : "Approve"} ending the ${row.kpi.code} target for ${row.employee.full_name}` : ""}
      </DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {save.error instanceof ApiError && !errors.note && <Alert severity="error">{save.error.message}</Alert>}
          {row && <Typography variant="body2">Last day {formatBusinessDate(row.last_day)}. Reason given: {row.reason}</Typography>}
          {!reject && <Alert severity="info">Once approved, the target ends on the last day.</Alert>}
          <TextField size="small" label={reject ? "Reason for rejecting" : "Reason for approving"} value={note}
            onChange={(e) => setNote(e.target.value)} multiline minRows={2} error={!!errors.note} helperText={errors.note ?? "Required."} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color={reject ? "error" : "primary"} disabled={!note.trim() || save.isPending}
          onClick={() => save.mutate()}>{reject ? "Reject" : "Approve"}</Button>
      </DialogActions>
    </Dialog>
  );
}

function WithdrawEndRequestDialog({ row, onClose }: { row: Request | null; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const save = useCfgMutation(() => cfgApi.withdrawEndRequest((row as Request).id, { reason: reason.trim() }), () => onClose());
  useEffect(() => { if (row) { setReason(""); save.reset(); } }, [row?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const errors = cfgErrors(save.error);
  return (
    <Dialog open={!!row} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="withdraw-end-title">
      <DialogTitle id="withdraw-end-title">
        {row ? `Withdraw the end request for the ${row.kpi.code} target of ${row.employee.full_name}` : ""}
      </DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {save.error instanceof ApiError && !errors.reason && <Alert severity="error">{save.error.message}</Alert>}
          <TextField size="small" label="Reason for withdrawing" value={reason} onChange={(e) => setReason(e.target.value)}
            multiline minRows={2} error={!!errors.reason} helperText={errors.reason ?? "Required."} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!reason.trim() || save.isPending} onClick={() => save.mutate()}>Withdraw request</Button>
      </DialogActions>
    </Dialog>
  );
}
