import { Button, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { CALL_OUTCOMES, type CallOutcome } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { CALL_OUTCOME_LABEL } from "./labels";
import { useLogCall } from "./queries";

const fieldError = (e: unknown, name: string) => (e instanceof ApiError ? e.fields?.[name]?.join(" ") : undefined);

/** A datetime-local value is business time (IST); send it with an explicit +05:30 offset. */
export const istIso = (local: string) => (local ? `${local}:00+05:30` : undefined);

/** Log a call on a lead assigned to the signed-in RM. Actor and logging time are the server's. */
export function CallLogForm({ leadId }: { leadId: number }) {
  const log = useLogCall(leadId);
  const [outcome, setOutcome] = useState<CallOutcome | "">("");
  const [notes, setNotes] = useState("");
  const [calledAt, setCalledAt] = useState("");
  const [followup, setFollowup] = useState("");
  const submit = () => {
    if (!outcome) return;
    log.mutate(
      { outcome, notes, called_at: istIso(calledAt), next_followup_at: istIso(followup) ?? null },
      { onSuccess: () => { setOutcome(""); setNotes(""); setCalledAt(""); setFollowup(""); } },
    );
  };
  const err = (n: string) => fieldError(log.error, n);
  const knownFields = ["outcome", "notes", "called_at", "next_followup_at"];
  const otherError = log.error instanceof ApiError && log.error.fields && knownFields.some((k) => log.error instanceof ApiError && log.error.fields?.[k]) ? null : log.error;
  return (
    <Paper sx={{ p: 2 }} component="form" aria-label="Log a call" onSubmit={(e: React.FormEvent) => { e.preventDefault(); submit(); }}>
      <Typography variant="h3" component="h2">Log a call</Typography>
      <Stack spacing={2} sx={{ pt: 1 }}>
        <TextField select size="small" required label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as CallOutcome)}
          error={!!err("outcome")} helperText={err("outcome")}>
          {CALL_OUTCOMES.map((o) => <MenuItem key={o} value={o}>{CALL_OUTCOME_LABEL[o]}</MenuItem>)}
        </TextField>
        <TextField size="small" label="Notes" multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)}
          error={!!err("notes")} helperText={err("notes")} />
        <TextField size="small" type="datetime-local" label="Call time (IST)" value={calledAt} onChange={(e) => setCalledAt(e.target.value)}
          slotProps={{ inputLabel: { shrink: true } }} error={!!err("called_at")} helperText={err("called_at") ?? "Leave empty for now."} />
        <TextField size="small" type="datetime-local" label="Next follow-up (IST)" value={followup} onChange={(e) => setFollowup(e.target.value)}
          slotProps={{ inputLabel: { shrink: true } }} error={!!err("next_followup_at")} helperText={err("next_followup_at") ?? "Optional. Logging a call without one clears the current follow-up."} />
        <ApiErrorAlert error={otherError} />
        <Button type="submit" variant="contained" disabled={!outcome || log.isPending} sx={{ alignSelf: "flex-start" }}>Save call</Button>
      </Stack>
    </Paper>
  );
}
