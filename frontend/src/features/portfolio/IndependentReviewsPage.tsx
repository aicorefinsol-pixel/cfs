/** Portfolio Package 3: the independent post-execution review. A different eligible Operations employee than the
 * executor decides Satisfactory or Exception raised. The server says who may review (can_review); someone who
 * may not gets no form. "Executed", "Review pending" and "Escalation open" are separate badges; there is no
 * deadline and no overdue indicator. */
import { Alert, Box, Button, Link, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { portfolioChangesApi, type ExecutionReviewItem } from "./changesApi";
import { changesKeys } from "./changesQueries";
import { formatAmount } from "./holdingsApi";
import { AccessGate, TaskBadges } from "./opsShared";

function DecisionForm({ item }: { item: ExecutionReviewItem }) {
  const qc = useQueryClient();
  const [outcome, setOutcome] = useState<"SATISFACTORY" | "EXCEPTION_RAISED">("SATISFACTORY");
  const [remarks, setRemarks] = useState("");
  const [evidence, setEvidence] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.decide(item.id, { version: item.version, outcome, remarks: remarks.trim(), evidence_reference: evidence.trim() }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["portfolio-changes"] }),
  });
  function submit() {
    const e: Record<string, string> = {};
    if (!remarks.trim()) e.remarks = "Remarks are required.";
    if (outcome === "EXCEPTION_RAISED" && !evidence.trim()) e.evidence = "An evidence reference is required when raising an exception.";
    setErrors(e);
    if (Object.keys(e).length === 0) run.mutate();
  }
  return (
    <Box component="form" aria-label={`Review decision for task ${item.task.id}`} onSubmit={(ev) => { ev.preventDefault(); submit(); }}>
      <Stack spacing={1.5} sx={{ maxWidth: 520 }}>
        <TextField select size="small" label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)}>
          <MenuItem value="SATISFACTORY">Satisfactory</MenuItem><MenuItem value="EXCEPTION_RAISED">Exception raised</MenuItem>
        </TextField>
        <TextField size="small" label="Remarks" value={remarks} onChange={(e) => setRemarks(e.target.value)} multiline minRows={2} error={!!errors.remarks} helperText={errors.remarks} />
        <TextField size="small" label="Evidence reference" value={evidence} onChange={(e) => setEvidence(e.target.value)} error={!!errors.evidence}
          helperText={errors.evidence ?? (outcome === "EXCEPTION_RAISED" ? "Required for an exception." : "Optional for a satisfactory review.")} />
        <ApiErrorAlert error={run.error} />
        <Button type="submit" variant="contained" disabled={run.isPending} sx={{ alignSelf: "flex-start" }}>Record review</Button>
      </Stack>
    </Box>
  );
}

function ReviewCard({ item }: { item: ExecutionReviewItem }) {
  const t = item.task;
  const ex = t.execution;
  return (
    <Box component="section" aria-label={`Execution review for task ${t.id}`} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
      <Stack spacing={1}>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <Typography variant="subtitle1">{t.client.name} — {t.area_label}: {t.product_display}</Typography>
          <TaskBadges status={t.status} reviewStatus={item.status} escalationOpen={t.escalation?.status === "OPEN"} />
        </Stack>
        {ex && (
          <Typography variant="body2">
            Executed by {ex.executed_by_name} on {ex.execution_date}; amount {formatAmount(ex.executed_amount)}; {ex.identifier_kind} {ex.identifier_value}; evidence {ex.evidence_reference}.
          </Typography>
        )}
        <Link component={RouterLink} to={`/portfolio-changes/${t.id}`}>Open task</Link>
        {item.status === "PENDING" && (item.can_review
          ? <DecisionForm item={item} />
          : <Alert severity="info">You cannot review this execution. A different eligible Operations employee than the executor reviews it.</Alert>)}
        {item.status !== "PENDING" && t.review && (
          <Typography variant="body2">Reviewed by {t.review.reviewer_name}: {t.review.remarks}</Typography>
        )}
      </Stack>
    </Box>
  );
}

function List() {
  const [status, setStatus] = useState("PENDING");
  const reviews = useQuery({ queryKey: changesKeys.reviews(status), queryFn: () => portfolioChangesApi.reviews(status) });
  const rows = reviews.data?.results ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Independent reviews</Typography>
      <Typography variant="body2" color="text.secondary">Executed changes wait here for a review by a different Operations employee.</Typography>
      <TextField select size="small" label="Review status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ maxWidth: 240 }}>
        <MenuItem value="PENDING">Review pending</MenuItem><MenuItem value="SATISFACTORY">Satisfactory</MenuItem><MenuItem value="EXCEPTION_RAISED">Exception raised</MenuItem>
      </TextField>
      <ApiErrorAlert error={reviews.error} />
      {reviews.isPending && <Typography>Loading…</Typography>}
      {reviews.data && rows.length === 0 && <Alert severity="info">No executions in this list.</Alert>}
      {rows.map((item) => <ReviewCard key={item.id} item={item} />)}
    </Stack>
  );
}

export function IndependentReviewsPage() {
  return <AccessGate flag={(a) => a.can_independent_review}>{() => <List />}</AccessGate>;
}
