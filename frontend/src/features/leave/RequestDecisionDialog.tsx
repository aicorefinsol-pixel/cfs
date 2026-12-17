/** Leave Management phase 4: the complete record of one request for a reviewer, with the decision
 * buttons the server allows. Approve / Reject appear only when the server says this person can
 * decide (`can_decide`); Revoke only for a holder of the revoke permission and only for approved,
 * untaken days. Every refusal (not enough balance, a changed request, a date after the last working
 * day) is shown as the server worded it and nothing is assumed to have happened. */
import {
  Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table,
  TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { StatusChip, problemText } from "./MyLeavePage";
import {
  CATEGORY_LABEL, NOTICE_LABEL, requestApi, requestKeys, SLOT_LABEL, useRequestMutation, useReviewRequest,
  type RequestAccess,
} from "./requestApi";

type Mode = "approve" | "reject" | "revoke" | null;

export function RequestDecisionDialog({ id, access, onClose }: { id: number; access: RequestAccess; onClose: () => void }) {
  const qc = useQueryClient();
  const detail = useReviewRequest(id);
  const r = detail.data;
  const [mode, setMode] = useState<Mode>(null);
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [evidence, setEvidence] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const approve = useRequestMutation((v: { version: number; note: string }) => requestApi.approve(id, v));
  const reject = useRequestMutation((v: { version: number; reason: string; note: string }) => requestApi.reject(id, v));
  const revoke = useRequestMutation((v: { version: number; reason: string; evidence: string; days?: number[] }) => requestApi.revoke(id, v));
  const error = approve.error ?? reject.error ?? revoke.error ?? detail.error;
  const stale = error instanceof ApiError && error.code === "leave_request_stale";
  const revocable = (r?.days_detail ?? []).filter((d) => d.status === "RESERVED");
  const canRevoke = access.can_revoke && !!r && ["APPROVED", "PARTIALLY_REVOKED"].includes(r.status) && revocable.length > 0;
  const reload = () => {
    approve.reset(); reject.reset(); revoke.reset();
    void qc.invalidateQueries({ queryKey: requestKeys.one(id) });
  };
  const done = { onSuccess: onClose };
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="leave-dlg-decision">
      <DialogTitle id="leave-dlg-decision">Leave request {id}</DialogTitle>
      <DialogContent>
        <Stack spacing={2}>
          <ApiErrorAlert error={error} />
          {problemText(error).length > 0 && <Alert severity="warning">{problemText(error).join(" ")}</Alert>}
          {stale && <Alert severity="info" action={<Button color="inherit" size="small" onClick={reload}>Reload the request</Button>}>
            The request changed after you opened it. Reload it before deciding.</Alert>}
          {r && (
            <>
              <Typography>
                <strong>{r.employee_name}</strong> ({CATEGORY_LABEL[r.applicant_category] ?? r.applicant_category}) asks for {r.leave_type_code},{" "}
                {r.first_date === r.last_date ? r.first_date : `${r.first_date} to ${r.last_date}`}, {r.total_days} day(s),{" "}
                {r.charged_days} charged to the balance. <StatusChip status={r.status} />
              </Typography>
              <Typography>Notice class: {NOTICE_LABEL[r.notice_class] ?? r.notice_class}</Typography>
              {r.beyond_leaving_date && (
                <Alert severity="warning">A requested date is after the employee's last working day, so the whole request cannot be approved.</Alert>
              )}
              {r.category_flags.length > 0 && (
                <Alert severity="warning">Classification flag for administrative review: {r.category_flags.join(", ")}.</Alert>
              )}
              {r.reason && <Typography>Reason: {r.reason}</Typography>}
              {r.evidence && <Typography>Supporting reference: {r.evidence}</Typography>}
              {r.reviewer_note && <Typography>Reviewer note: {r.reviewer_note}</Typography>}
              {r.decision_reason && <Typography>Decision reason: {r.decision_reason}</Typography>}
              <Typography variant="caption" color="text.secondary">Notice policy digest {r.notice_policy_digest}</Typography>
              <Box sx={{ overflowX: "auto" }}>
                <Table size="small" aria-label="Days of this request">
                  <TableHead><TableRow>
                    <TableCell /><TableCell>Date</TableCell><TableCell>Part of day</TableCell><TableCell>Charged</TableCell><TableCell>Day class</TableCell>
                    <TableCell>Policy</TableCell><TableCell>Status</TableCell>
                  </TableRow></TableHead>
                  <TableBody>
                    {r.days_detail.map((d) => (
                      <TableRow key={d.id}>
                        <TableCell>
                          {canRevoke && mode === "revoke" && d.status === "RESERVED" && (
                            <Checkbox size="small" inputProps={{ "aria-label": `Revoke ${d.leave_date}` }} checked={picked.includes(d.id)}
                              onChange={(e) => setPicked((p) => (e.target.checked ? [...p, d.id] : p.filter((x) => x !== d.id)))} />
                          )}
                        </TableCell>
                        <TableCell>{d.leave_date}</TableCell><TableCell>{SLOT_LABEL[d.slot]}</TableCell><TableCell>{d.charge_days}</TableCell>
                        <TableCell>{d.day_kind.replace(/_/g, " ").toLowerCase()}</TableCell>
                        <TableCell>v{d.policy_version_number} {d.policy_digest.slice(0, 12)}</TableCell>
                        <TableCell><StatusChip status={d.status} />{d.release_reason ? ` ${d.release_reason}` : ""}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Box>
              <Typography variant="subtitle2">History</Typography>
              <Box component="ul" aria-label="History" sx={{ m: 0, pl: 3 }}>
                {r.events.map((e) => (
                  <li key={e.id}>{e.event_type.replace(/_/g, " ").toLowerCase()} - {e.actor_name ?? "system"} - {e.occurred_at.slice(0, 10)}{e.reason ? ` - ${e.reason}` : ""}</li>
                ))}
              </Box>
              {mode === "approve" && (
                <TextField label="Note (internal)" value={note} onChange={(e) => setNote(e.target.value)} multiline minRows={2} />
              )}
              {mode === "reject" && (
                <TextField label="Reason for rejecting" required value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2}
                  helperText="The employee will read this." />
              )}
              {mode === "revoke" && (
                <>
                  <Typography variant="body2">Tick the days to revoke, or tick none to revoke every approved, untaken day. Taken days are never changed.</Typography>
                  <TextField label="Reason for revoking" required value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} />
                  <TextField label="Supporting evidence or reference" required value={evidence} onChange={(e) => setEvidence(e.target.value)} />
                </>
              )}
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        {r && mode === null && (
          <>
            {r.can_decide && <Button variant="contained" onClick={() => setMode("approve")}>Approve</Button>}
            {r.can_decide && <Button color="error" onClick={() => setMode("reject")}>Reject</Button>}
            {canRevoke && <Button color="warning" onClick={() => setMode("revoke")}>Revoke approved leave</Button>}
          </>
        )}
        {r && mode === "approve" && (
          <Button variant="contained" disabled={approve.isPending} onClick={() => approve.mutate({ version: r.version, note: note.trim() }, done)}>Confirm approval</Button>
        )}
        {r && mode === "reject" && (
          <Button variant="contained" color="error" disabled={reason.trim() === "" || reject.isPending}
            onClick={() => reject.mutate({ version: r.version, reason: reason.trim(), note: "" }, done)}>Confirm rejection</Button>
        )}
        {r && mode === "revoke" && (
          <Button variant="contained" color="warning" disabled={reason.trim() === "" || evidence.trim() === "" || revoke.isPending}
            onClick={() => revoke.mutate({ version: r.version, reason: reason.trim(), evidence: evidence.trim(), ...(picked.length ? { days: picked } : {}) }, done)}>
            Confirm revocation
          </Button>
        )}
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
