import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { DENIAL_EVIDENCE_LABEL, type DenialEvidenceKind, type MyLead } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useRequestClosure } from "./queries";

/** Not Interested request, RM side. The lead stays open until Marketing decides. Since 18 Oct
 * (policy s11, D-12) the client's denial must be evidenced: the kind of record (call recording,
 * message, other) and its reference. */
export function ClosureRm({ lead }: { lead: MyLead }) {
  const request = useRequestClosure(lead.id);
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [evidenceKind, setEvidenceKind] = useState<DenialEvidenceKind | "">("");
  const [evidenceRef, setEvidenceRef] = useState("");
  const pending = lead.closure_pending ?? null;
  const rejected = lead.last_closure_rejection ?? null;
  const fieldError = (name: string) => request.error instanceof ApiError ? request.error.fields?.[name]?.join(" ") : undefined;
  const reasonError = fieldError("reason");
  const kindError = fieldError("evidence_kind");
  const refError = fieldError("evidence_ref");
  const close = () => { setOpen(false); setReason(""); setEvidenceKind(""); setEvidenceRef(""); request.reset(); };
  const ready = !!reason.trim() && !!evidenceKind && !!evidenceRef.trim();
  return (
    <Stack spacing={1}>
      {pending && (
        <Alert severity="info" role="status">
          <strong>Not Interested request pending Marketing review.</strong>{" "}
          Submitted by {pending.requested_by} on <DateTimeText value={pending.requested_at} />. Reason: {pending.reason}
        </Alert>
      )}
      {!pending && rejected && (
        <Alert severity="warning" role="status">
          <strong>Marketing rejected the last Not Interested request.</strong>{" "}
          <DateTimeText value={rejected.decided_at} /> — {rejected.decision_note}
        </Alert>
      )}
      {!pending && (
        <Typography>
          <Button variant="outlined" color="warning" onClick={() => setOpen(true)}>Not Interested</Button>
        </Typography>
      )}
      {open && (
        <Dialog open onClose={close} fullWidth maxWidth="xs">
          <DialogTitle>Request to close as Not Interested</DialogTitle>
          <DialogContent>
            <Stack spacing={2} sx={{ pt: 1 }}>
              <Typography variant="body2" color="text.secondary">The lead stays with you until Marketing approves or rejects this request.</Typography>
              <TextField size="small" required multiline minRows={2} label="Reason" value={reason} onChange={(e) => setReason(e.target.value)}
                error={!!reasonError} helperText={reasonError} />
              <TextField select size="small" required label="Evidence of the denial" value={evidenceKind}
                onChange={(e) => setEvidenceKind(e.target.value as DenialEvidenceKind)} error={!!kindError} helperText={kindError}>
                {(Object.keys(DENIAL_EVIDENCE_LABEL) as DenialEvidenceKind[]).map((k) => <MenuItem key={k} value={k}>{DENIAL_EVIDENCE_LABEL[k]}</MenuItem>)}
              </TextField>
              <TextField size="small" required label="Evidence reference" value={evidenceRef} onChange={(e) => setEvidenceRef(e.target.value)}
                error={!!refError} helperText={refError ?? "Recording ID, message screenshot name or file reference."} />
              {!reasonError && !kindError && !refError && <ApiErrorAlert error={request.error} />}
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button onClick={close}>Cancel</Button>
            <Button variant="contained" disabled={!ready || request.isPending}
              onClick={() => request.mutate({ reason, evidence_kind: evidenceKind, evidence_ref: evidenceRef.trim() }, { onSuccess: close })}>Submit request</Button>
          </DialogActions>
        </Dialog>
      )}
    </Stack>
  );
}
