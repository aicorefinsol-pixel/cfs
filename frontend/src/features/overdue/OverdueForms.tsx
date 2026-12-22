import { Alert, Button, FormControl, FormControlLabel, FormHelperText, FormLabel, MenuItem, Radio, RadioGroup, Stack, TextField } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { OVERDUE_CAUSES, type OverdueCase, type OverdueCause, type OverdueReviewDecision } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { OVERDUE_CAUSE_LABEL } from "./labels";
import { useDecideOverdueCase, useSubmitOverdueReason } from "./queries";

const MAX_TEXT = 4000; // backend limit (SubmitReasonSerializer / ReviewSerializer)

/** Client checks mirror the backend: a required choice and required, non-blank text. */
function required(value: string, label: string): string | undefined {
  if (!value.trim()) return `${label} is required.`;
  if (value.length > MAX_TEXT) return `Use at most ${MAX_TEXT} characters.`;
  return undefined;
}

function serverFieldError(error: unknown, name: string): string | undefined {
  return error instanceof ApiError ? error.fields?.[name]?.join(" ") : undefined;
}

/** Errors that belong to no field (403, 409, …) are shown above the form. */
function formLevelError(error: unknown, fields: string[]): unknown {
  if (!(error instanceof ApiError)) return error;
  return fields.some((f) => error.fields?.[f]) ? null : error;
}

function CausePicker({ label, value, onChange, error, required: isRequired = true }: {
  label: string; value: OverdueCause | ""; onChange: (v: OverdueCause) => void; error?: string; required?: boolean;
}) {
  return (
    <TextField select size="small" label={label} required={isRequired} value={value} error={!!error} helperText={error}
      onChange={(e) => onChange(e.target.value as OverdueCause)} sx={{ maxWidth: 320 }}>
      {OVERDUE_CAUSES.map((c) => <MenuItem key={c} value={c}>{OVERDUE_CAUSE_LABEL[c]}</MenuItem>)}
    </TextField>
  );
}

/** The employee on the case submits the reason once (shown only when the server allows it). */
export function ReasonForm({ overdueCase, onDone }: { overdueCase: OverdueCase; onDone: () => void }) {
  const submit = useSubmitOverdueReason(overdueCase.id);
  const resubmitting = overdueCase.status === "CLARIFICATION_REQUIRED";
  const [category, setCategory] = useState<OverdueCause | "">(resubmitting ? overdueCase.reason_category : "");
  const [explanation, setExplanation] = useState(resubmitting ? overdueCase.explanation : "");
  const [checked, setChecked] = useState(false);
  const categoryError = checked && !category ? "Choose a reason category." : undefined;
  const explanationError = checked ? required(explanation, "An explanation") : undefined;

  const send = () => {
    setChecked(true);
    if (!category || required(explanation, "An explanation")) return;
    // mutateAsync: the form unmounts once the server says it is submitted; the parent's notice must not depend on it.
    submit.mutateAsync({ version: overdueCase.version, reason_category: category, explanation }).then(onDone, () => undefined);
  };

  return (
    <Stack component="form" aria-label="Submit your reason" spacing={1.5} sx={{ mt: 1 }} noValidate
      onSubmit={(e) => { e.preventDefault(); send(); }}>
      <ApiErrorAlert error={formLevelError(submit.error, ["reason_category", "explanation", "version"])} />
      <CausePicker label="Reason category" value={category} onChange={setCategory}
        error={categoryError ?? serverFieldError(submit.error, "reason_category")} />
      <TextField label="Explanation" required multiline minRows={3} value={explanation}
        onChange={(e) => setExplanation(e.target.value)} inputProps={{ maxLength: MAX_TEXT }}
        error={!!(explanationError ?? serverFieldError(submit.error, "explanation"))}
        helperText={explanationError ?? serverFieldError(submit.error, "explanation") ?? (resubmitting ? "Answer the reviewer's question." : "Explain what delayed the task.")} />
      <div><Button type="submit" variant="contained" disabled={submit.isPending}>{resubmitting ? "Resubmit reason" : "Submit reason"}</Button></div>
    </Stack>
  );
}

/** An eligible reviewer accepts, rejects or asks for clarification (shown only when the server allows it).
 * Dec 2026: three decisions. A remark is required to reject or ask for clarification, and a cause to reject. */
export function ReviewForm({ overdueCase, onDone }: { overdueCase: OverdueCase; onDone: (decision: OverdueReviewDecision) => void }) {
  const decide = useDecideOverdueCase(overdueCase.id);
  const [decision, setDecision] = useState<OverdueReviewDecision | "">("");
  const [cause, setCause] = useState<OverdueCause | "">("");
  const [remark, setRemark] = useState("");
  const [checked, setChecked] = useState(false);
  const needsRemark = decision === "REJECTED" || decision === "CLARIFICATION_REQUIRED";
  const decisionError = checked && !decision ? "Choose a decision." : undefined;
  const causeError = checked && decision === "REJECTED" && !cause ? "Choose the authoritative cause." : undefined;
  const remarkError = checked && needsRemark ? required(remark, "A review remark") : undefined;

  const send = () => {
    setChecked(true);
    if (!decision || (decision === "REJECTED" && !cause) || (needsRemark && required(remark, "A review remark"))) return;
    const body = {
      version: overdueCase.version, decision, ...(remark.trim() ? { remark } : {}),
      ...(cause && decision !== "CLARIFICATION_REQUIRED" ? { cause } : {}),
    };
    decide.mutateAsync(body).then(() => onDone(decision), () => undefined); // error stays on the mutation
  };

  return (
    <Stack component="form" aria-label="Record your review" spacing={1.5} sx={{ mt: 1 }} noValidate
      onSubmit={(e) => { e.preventDefault(); send(); }}>
      <ApiErrorAlert error={formLevelError(decide.error, ["decision", "cause", "remark", "version"])} />
      <FormControl error={!!decisionError} component="fieldset">
        <FormLabel component="legend">Decision</FormLabel>
        <RadioGroup row value={decision} onChange={(e) => setDecision(e.target.value as OverdueReviewDecision)}>
          <FormControlLabel value="ACCEPTED" control={<Radio />} label="Accept" />
          <FormControlLabel value="REJECTED" control={<Radio />} label="Reject" />
          <FormControlLabel value="CLARIFICATION_REQUIRED" control={<Radio />} label="Clarification required" />
        </RadioGroup>
        {decisionError && <FormHelperText>{decisionError}</FormHelperText>}
      </FormControl>
      {decision === "REJECTED" && <Alert severity="info">Rejecting is final: the case is closed with your cause and remark.</Alert>}
      {decision === "ACCEPTED" && <Alert severity="info">Accepting is final. The employee&apos;s reason is recorded unless you choose another cause.</Alert>}
      {decision === "CLARIFICATION_REQUIRED" && <Alert severity="info">The employee is asked to explain again; the case returns to the queue when they resubmit.</Alert>}
      {(decision === "REJECTED" || decision === "ACCEPTED") && (
        <CausePicker label={decision === "REJECTED" ? "Authoritative cause" : "Authoritative cause (optional)"} value={cause} onChange={setCause}
          error={causeError ?? serverFieldError(decide.error, "cause")} required={decision === "REJECTED"} />
      )}
      <TextField label="Review remark" required={needsRemark} multiline minRows={3} value={remark}
        onChange={(e) => setRemark(e.target.value)} inputProps={{ maxLength: MAX_TEXT }}
        error={!!(remarkError ?? serverFieldError(decide.error, "remark"))}
        helperText={remarkError ?? serverFieldError(decide.error, "remark")} />
      <div><Button type="submit" variant="contained" disabled={decide.isPending}>Record decision</Button></div>
    </Stack>
  );
}
