import { Button, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { leadHubApi, type SlaClock } from "./leadHubApi";

/** The employee explains a missed stage. The reason is stored on the clock; it never clears the overdue flag. */
export function OverdueReasonForm({ sla }: { sla: SlaClock }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const m = useMutation({ mutationFn: () => leadHubApi.overdueReason(sla.id, reason), onSuccess: () => { setReason(""); void qc.invalidateQueries({ queryKey: ["leadhub"] }); } });
  return (
    <Stack component="form" spacing={1} sx={{ mt: 1 }} aria-label={`Overdue reason ${sla.label}`} onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>
      <Typography variant="subtitle2">Reason for delay: {sla.label}</Typography>
      <TextField size="small" multiline minRows={2} label="Reason" required value={reason} onChange={(e) => setReason(e.target.value)} />
      <ApiErrorAlert error={m.error} />
      <Button type="submit" size="small" variant="contained" disabled={m.isPending || !reason.trim()} sx={{ alignSelf: "flex-start" }}>Submit reason</Button>
    </Stack>
  );
}

/** Admin rejected the explanation or asked for clarification: the employee answers; the case returns to Pending Review.
 * The answer never moves the deadline or the completion time. */
export function OverdueResponseForm({ sla }: { sla: SlaClock }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const m = useMutation({ mutationFn: () => leadHubApi.respondOverdue(sla.id, text), onSuccess: () => { setText(""); void qc.invalidateQueries({ queryKey: ["leadhub"] }); } });
  const needs = sla.review?.status === "CLARIFICATION_REQUIRED" ? "Admin asked for clarification" : "Admin did not accept the reason";
  return (
    <Stack component="form" spacing={1} sx={{ mt: 1 }} aria-label={`Respond to review ${sla.label}`} onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>
      <Typography variant="subtitle2">{needs}: {sla.label}</Typography>
      {sla.review?.admin_comment && <Typography variant="body2">Admin comment: {sla.review.admin_comment}</Typography>}
      <TextField size="small" multiline minRows={2} label="Your response" required value={text} onChange={(e) => setText(e.target.value)} />
      <ApiErrorAlert error={m.error} />
      <Button type="submit" size="small" variant="contained" disabled={m.isPending || text.trim().length < 5} sx={{ alignSelf: "flex-start" }}>Send response</Button>
    </Stack>
  );
}
