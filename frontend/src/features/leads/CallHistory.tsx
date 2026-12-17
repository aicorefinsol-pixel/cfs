import { Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import type { LeadCallHistory } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useVoidCall } from "./queries";

const MIN_REASON = 10;

/** Newest first. Actor names are shown only when permitted by the API; notes and timestamps are retained.
 * Item I: when `leadId` is given (the RM's own lead page), a call the RM logged can be marked as a
 * duplicate of an earlier call they logged. It stays in the history, struck through, and no longer
 * counts for R08 / R09 / R10 / R15. Nothing is ever deleted. */
export function CallHistory({ calls, nextFollowupAt, leadId }: { calls: LeadCallHistory[]; nextFollowupAt: string | null; leadId?: number }) {
  const [voiding, setVoiding] = useState<LeadCallHistory | null>(null);
  // Earlier, still-counting calls the same person logged: the only valid "original" choices.
  const originalsFor = (c: LeadCallHistory) =>
    calls.filter((o) => o.id !== c.id && !o.voided && o.logged_by === "You" && o.logged_at <= c.logged_at);
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2">Call history</Typography>
      {nextFollowupAt && (
        <Typography sx={{ mb: 1 }}>Next follow-up: <strong><DateTimeText value={nextFollowupAt} /></strong></Typography>
      )}
      {calls.length === 0 && <Typography color="text.secondary">No calls recorded yet.</Typography>}
      <Stack component="ol" spacing={1.5} sx={{ m: 0, pl: 3 }} aria-label="Call history">
        {calls.map((c) => (
          <li key={c.id}>
            <span style={c.voided ? { textDecoration: "line-through" } : undefined}><strong>{c.outcome_label}</strong> · called <DateTimeText value={c.called_at} /></span>
            {c.voided && <Chip size="small" sx={{ ml: 1 }} label="Duplicate — not counted" />}
            <Typography variant="body2" color="text.secondary">
              Logged by {c.logged_by} on <DateTimeText value={c.logged_at} />
              {c.next_followup_at && <> · follow-up set for <DateTimeText value={c.next_followup_at} /></>}
            </Typography>
            {c.notes && <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>{c.notes}</Typography>}
            {c.voided && c.void_reason && <Typography variant="body2" color="text.secondary">Marked duplicate: {c.void_reason}</Typography>}
            {leadId !== undefined && !c.voided && c.logged_by === "You" && originalsFor(c).length > 0 && (
              <Button size="small" onClick={() => setVoiding(c)}>Mark as duplicate</Button>
            )}
          </li>
        ))}
      </Stack>
      {voiding && leadId !== undefined && (
        <VoidCallDialog leadId={leadId} call={voiding} originals={originalsFor(voiding)} onClose={() => setVoiding(null)} />
      )}
    </Paper>
  );
}

function VoidCallDialog({ leadId, call, originals, onClose }: { leadId: number; call: LeadCallHistory; originals: LeadCallHistory[]; onClose: () => void }) {
  const voidCall = useVoidCall(leadId);
  const [original, setOriginal] = useState(originals.length === 1 ? String(originals[0].id) : "");
  const [reason, setReason] = useState("");
  const fieldErr = (f: string) => (voidCall.error instanceof ApiError ? voidCall.error.fields?.[f]?.join(" ") : undefined);
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Mark call as duplicate</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography variant="body2">
          The call stays in the history but no longer counts for call activity, follow-up or first-response metrics. This cannot be undone,
          and is refused once the month's KRA is under review or finalized.
        </Typography>
        <TextField select label="Duplicate of" required value={original} onChange={(e) => setOriginal(e.target.value)}
          error={!!fieldErr("duplicate_of")} helperText={fieldErr("duplicate_of")}>
          {originals.map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.outcome_label} · {new Date(o.called_at).toLocaleString("en-IN")}</MenuItem>)}
        </TextField>
        <TextField label="Reason" required multiline value={reason} onChange={(e) => setReason(e.target.value)}
          error={!!fieldErr("reason")} helperText={fieldErr("reason") ?? `At least ${MIN_REASON} characters.`} />
        <ApiErrorAlert error={voidCall.error} />
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color="warning" disabled={voidCall.isPending || !original || reason.trim().length < MIN_REASON}
          onClick={() => voidCall.mutate({ callId: call.id, duplicate_of: Number(original), reason: reason.trim() }, { onSuccess: onClose })}>
          Mark duplicate
        </Button>
      </DialogActions>
    </Dialog>
  );
}
