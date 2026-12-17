/** P-21 (round 2): the month's Review Log (policy s11) for reviewers, and the employee's
 * acknowledgement of a FINALIZED month. The backend decides who may write (reviewers, never on
 * their own month; HR reviewers for HR months) and refuses a corrective action without an owner and a
 * due date; this screen only collects the fields and shows the server's answers. */
import { Alert, Box, Button, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { reviewLogApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { performanceKeys } from "./api";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

export function ReviewLogPanel({ monthId, employeeId, employeeName, canWrite }: {
  monthId: number; employeeId: number; employeeName?: string; canWrite: boolean;
}) {
  const qc = useQueryClient();
  const key = ["performance", "months", "review-notes", monthId];
  const notes = useQuery({ queryKey: key, queryFn: () => reviewLogApi.notes(monthId) });
  const [form, setForm] = useState({ discussion: "", corrective_action: "", owner: "", due_date: "" });
  const add = useMutation({
    mutationFn: () => reviewLogApi.add(monthId, {
      discussion: form.discussion, corrective_action: form.corrective_action,
      action_owner: form.owner ? Number(form.owner) : null, due_date: form.due_date || null,
    }),
    onSuccess: async () => {
      setForm({ discussion: "", corrective_action: "", owner: "", due_date: "" });
      await qc.invalidateQueries({ queryKey: key });
    },
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const action = form.corrective_action.trim() !== "";
  const ready = form.discussion.trim() && (!action || (form.owner && form.due_date));
  return (
    <Paper sx={{ p: 2 }} component="section" aria-label="Review log">
      <Typography variant="h6" component="h2">Review log</Typography>
      {notes.isError && <ApiErrorAlert error={notes.error} />}
      {notes.data && notes.data.length === 0 && <Typography color="text.secondary">No review discussion recorded yet.</Typography>}
      <Stack spacing={1} sx={{ my: 1 }}>
        {(notes.data ?? []).map((n) => (
          <Box key={n.id}>
            <Typography variant="body2"><DateTimeText value={n.created_at} /> · {n.created_by}</Typography>
            <Typography>{n.discussion}</Typography>
            {n.corrective_action && (
              <Typography variant="body2">Corrective action: {n.corrective_action}
                {n.due_date ? ` · due ${n.due_date}` : ""}{n.action_owner === employeeId ? ` · owner ${employeeName ?? "the employee"}` : ""}</Typography>
            )}
          </Box>
        ))}
      </Stack>
      {canWrite && (
        <Stack spacing={1.5} sx={{ maxWidth: 560 }}>
          <TextField label="Discussion" required multiline minRows={2} value={form.discussion} onChange={set("discussion")}
            error={!!fieldErr(add.error, "discussion")} helperText={fieldErr(add.error, "discussion")} />
          <TextField label="Corrective action (optional)" value={form.corrective_action} onChange={set("corrective_action")} />
          {action && (
            <Stack direction="row" spacing={1}>
              <TextField select label="Action owner" required value={form.owner} onChange={set("owner")} sx={{ minWidth: 220 }}
                error={!!fieldErr(add.error, "action_owner")} helperText={fieldErr(add.error, "action_owner")}>
                <MenuItem value={String(employeeId)}>{employeeName ?? "The employee"}</MenuItem>
              </TextField>
              <TextField type="date" label="Due date" required value={form.due_date} onChange={set("due_date")}
                slotProps={{ inputLabel: { shrink: true } }} />
            </Stack>
          )}
          <ApiErrorAlert error={add.error} />
          <Box><Button variant="outlined" disabled={!ready || add.isPending} onClick={() => add.mutate()}>Add to review log</Button></Box>
        </Stack>
      )}
    </Paper>
  );
}

/** The employee's own FINALIZED month: acknowledge it once (policy s11 "both sign"). */
export function AcknowledgeMonth({ monthId, acknowledgedAt }: { monthId: number; acknowledgedAt: string | null | undefined }) {
  const qc = useQueryClient();
  const ack = useMutation({
    mutationFn: () => reviewLogApi.acknowledge(monthId),
    onSuccess: () => qc.invalidateQueries({ queryKey: performanceKeys.myMonth(monthId) }),
  });
  if (acknowledgedAt) {
    return <Alert severity="success" role="status">You acknowledged this month on <DateTimeText value={acknowledgedAt} />.</Alert>;
  }
  return (
    <Stack spacing={1} sx={{ alignItems: "flex-start" }}>
      <Typography variant="body2" color="text.secondary">
        Acknowledging confirms you have seen this finalized month and its review. It does not change any score.
      </Typography>
      <ApiErrorAlert error={ack.error} />
      <Button variant="outlined" disabled={ack.isPending} onClick={() => ack.mutate()}>Acknowledge this month</Button>
    </Stack>
  );
}
