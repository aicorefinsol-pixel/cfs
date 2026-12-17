/** Leave Management phase 4: the signed-in employee's OWN leave requests. Submitting reserves
 * nothing; the balance is reserved only when a reviewer approves. After submission a request is not
 * edited: it is withdrawn and submitted again. This view never shows reviewer notes, the evidence
 * of a revocation, policy digests or category flags (the server does not send them either). */
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, MenuItem, Stack, Table,
  TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import { useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useLeaveTypes } from "./api";
import {
  moduleOff, NOTICE_LABEL, requestApi, SLOT_LABEL, STATUS_LABEL, useMyRequest, useMyRequests, useRequestAccess,
  useRequestMutation, type DaySlot,
} from "./requestApi";

export const statusColor = (status: string): "default" | "success" | "error" | "warning" | "info" =>
  ({ APPROVED: "success", COMPLETED: "success", TAKEN: "success", REJECTED: "error", REVOKED: "error", RELEASED: "error",
    PARTIALLY_REVOKED: "warning", SUBMITTED: "info", REQUESTED: "info" } as const)[status as "APPROVED"] ?? "default";

export function StatusChip({ status }: { status: string }) {
  return <Chip size="small" color={statusColor(status)} label={STATUS_LABEL[status] ?? status} />;
}

export function newKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  return c?.randomUUID ? c.randomUUID() : `k${Date.now()}${Math.random().toString(16).slice(2)}`;
}

/** Field problems of a server error, one line each (the rule that refused the request). */
export function problemText(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  return Object.values(error.fields ?? {}).flat();
}

interface Row { date: string; slot: DaySlot }

function NewRequestDialog({ onClose }: { onClose: () => void }) {
  const types = useLeaveTypes();
  const key = useRef(newKey()); // one key per opening: a retry of the same form never creates a second request
  const [type, setType] = useState("");
  const [rows, setRows] = useState<Row[]>([{ date: "", slot: "FULL" }]);
  const [reason, setReason] = useState("");
  const [evidence, setEvidence] = useState("");
  const submit = useRequestMutation(requestApi.submit);
  const set = (i: number, patch: Partial<Row>) => setRows((all) => all.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  const ready = type !== "" && rows.length > 0 && rows.every((r) => r.date !== "");
  const send = () =>
    submit.mutate(
      { leave_type: type, days: rows, client_key: key.current, reason: reason.trim(), evidence: evidence.trim() },
      { onSuccess: onClose },
    );
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="leave-dlg-myl-1">
      <DialogTitle id="leave-dlg-myl-1">New leave request</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <Alert severity="info">
            Nothing is reserved when you submit. Your balance is reserved only if a reviewer approves the request. Weekly
            offs, public holidays and non-working Saturdays cannot be requested.
          </Alert>
          <ApiErrorAlert error={submit.error} />
          {problemText(submit.error).length > 0 && (
            <Alert severity="warning" role="list" aria-label="Problems with this request">
              {problemText(submit.error).map((line) => <div key={line} role="listitem">{line}</div>)}
            </Alert>
          )}
          <TextField select label="Leave type" value={type} onChange={(e) => setType(e.target.value)} required>
            {(types.data ?? []).filter((t) => t.is_active).map((t) => (
              <MenuItem key={t.code} value={t.code}>{t.code} - {t.name}</MenuItem>
            ))}
          </TextField>
          {rows.map((r, i) => (
            <Stack key={i} direction="row" spacing={1} alignItems="center">
              <TextField type="date" label={`Date ${i + 1}`} value={r.date} onChange={(e) => set(i, { date: e.target.value })}
                slotProps={{ inputLabel: { shrink: true } }} required />
              <TextField select label={`Part of day ${i + 1}`} value={r.slot} onChange={(e) => set(i, { slot: e.target.value as DaySlot })} sx={{ minWidth: 150 }}>
                {Object.entries(SLOT_LABEL).map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}
              </TextField>
              <IconButton aria-label={`Remove date ${i + 1}`} disabled={rows.length === 1} onClick={() => setRows((all) => all.filter((_, n) => n !== i))}>
                <DeleteOutlineIcon />
              </IconButton>
            </Stack>
          ))}
          <Box><Button size="small" onClick={() => setRows((all) => [...all, { date: "", slot: "FULL" }])}>Add a date</Button></Box>
          <TextField label="Reason" multiline minRows={2} value={reason} onChange={(e) => setReason(e.target.value)}
            helperText="Required for a short-notice or a retrospective (past-date) request." />
          <TextField label="Supporting reference" value={evidence} onChange={(e) => setEvidence(e.target.value)} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!ready || submit.isPending} onClick={send}>Submit request</Button>
      </DialogActions>
    </Dialog>
  );
}

function RequestDetailDialog({ id, onClose }: { id: number; onClose: () => void }) {
  const detail = useMyRequest(id);
  const withdraw = useRequestMutation((v: number) => requestApi.withdraw(id, v));
  const r = detail.data;
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="leave-dlg-detail">
      <DialogTitle id="leave-dlg-detail">Leave request {id}</DialogTitle>
      <DialogContent>
        <ApiErrorAlert error={detail.error ?? withdraw.error} />
        {r && (
          <Stack spacing={2}>
            <Typography>
              {r.leave_type_code} - {r.leave_type_name}, {r.first_date === r.last_date ? r.first_date : `${r.first_date} to ${r.last_date}`},{" "}
              {r.total_days} day(s) <StatusChip status={r.status} /> <Chip size="small" variant="outlined" label={NOTICE_LABEL[r.notice_class] ?? r.notice_class} />
            </Typography>
            {r.reason && <Typography>Reason: {r.reason}</Typography>}
            {r.status === "REJECTED" && r.decision_reason && <Alert severity="error">Rejected: {r.decision_reason}</Alert>}
            <Table size="small" aria-label="Days of this request">
              <TableHead><TableRow><TableCell>Date</TableCell><TableCell>Part of day</TableCell><TableCell>Days</TableCell><TableCell>Status</TableCell><TableCell>Note</TableCell></TableRow></TableHead>
              <TableBody>
                {r.days_detail.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell>{d.leave_date}</TableCell><TableCell>{SLOT_LABEL[d.slot]}</TableCell><TableCell>{d.days}</TableCell>
                    <TableCell><StatusChip status={d.status} /></TableCell>
                    <TableCell>{d.release_reason ? `Revoked: ${d.release_reason}` : ""}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Typography variant="subtitle2">History</Typography>
            <Box component="ul" aria-label="History" sx={{ m: 0, pl: 3 }}>
              {r.events.map((e) => (
                <li key={e.id}>{STATUS_LABEL[e.event_type] ?? e.event_type.replace(/_/g, " ").toLowerCase()} - {e.occurred_at.slice(0, 10)}{e.reason ? ` - ${e.reason}` : ""}</li>
              ))}
            </Box>
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        {r?.status === "SUBMITTED" && (
          <Button color="warning" disabled={withdraw.isPending} onClick={() => withdraw.mutate(r.version, { onSuccess: onClose })}>Withdraw request</Button>
        )}
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

export function MyLeavePage() {
  const access = useRequestAccess();
  const mine = useMyRequests();
  const [creating, setCreating] = useState(false);
  const [params, setParams] = useSearchParams();
  const [open, setOpenState] = useState<number | null>(() => Number(params.get("request")) || null);
  const setOpen = (id: number | null) => {
    setOpenState(id);
    if (id === null && params.has("request")) setParams({}, { replace: true });
  };
  if (access.isLoading) return null;
  if (access.error && moduleOff(access.error)) return <Typography component="h1" variant="h2">Leave requests are not available</Typography>;
  if (!access.data?.can_submit) return <Typography component="h1" variant="h2">You cannot submit leave requests</Typography>;
  return (
    <Stack spacing={3} component="section" aria-label="My leave">
      <Stack direction="row" justifyContent="space-between" alignItems="center">
        <Typography variant="h2" component="h1">My leave</Typography>
        <Button variant="contained" onClick={() => setCreating(true)}>New request</Button>
      </Stack>
      <ApiErrorAlert error={mine.error} />
      {(mine.data ?? []).length === 0 ? (
        <Typography color="text.secondary">You have not asked for any leave yet.</Typography>
      ) : (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small" aria-label="My leave requests">
            <TableHead><TableRow><TableCell>Request</TableCell><TableCell>Type</TableCell><TableCell>Dates</TableCell><TableCell>Days</TableCell><TableCell>Notice</TableCell><TableCell>Status</TableCell><TableCell /></TableRow></TableHead>
            <TableBody>
              {(mine.data ?? []).map((r) => (
                <TableRow key={r.id} aria-label={`Request ${r.id}`}>
                  <TableCell>{r.id}</TableCell><TableCell>{r.leave_type_code}</TableCell>
                  <TableCell>{r.first_date === r.last_date ? r.first_date : `${r.first_date} to ${r.last_date}`}</TableCell>
                  <TableCell>{r.total_days}</TableCell><TableCell>{NOTICE_LABEL[r.notice_class] ?? r.notice_class}</TableCell>
                  <TableCell><StatusChip status={r.status} /></TableCell>
                  <TableCell><Button size="small" aria-label={`Open request ${r.id}`} onClick={() => setOpen(r.id)}>Open</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
      {creating && <NewRequestDialog onClose={() => setCreating(false)} />}
      {open !== null && <RequestDetailDialog id={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}
