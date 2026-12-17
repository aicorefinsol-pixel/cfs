/** The monthly KRA review actions (Phase 7.3 API) as dialogs. Each dialog only collects what HR /
 * Admin enters, checks the obvious (required reason, number ranges) before sending, and shows the
 * backend's answer; the backend decides everything else (state, permission, the 50% month cap,
 * N/A rescaling, no self-review) and every request carries the month's `version`. */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, MenuItem, Stack, TextField,
} from "@mui/material";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import type {
  KraReviewApplication, KraReviewBlocker, KraReviewComponent, KraReviewKpi, KraReviewMonth, KraReviewRule,
} from "../../api/types";
import { useKraReviewAction } from "./api";
import { GAP_DECISIONS, NA_REASON_MIN_LENGTH, SCOPE_LABEL, points, weightPoints } from "./labels";

export type ReviewAction =
  | { type: "submit" }
  | { type: "finalize" }
  | { type: "return" }
  | { type: "reopen" }
  | { type: "adjust"; kpi: KraReviewKpi }
  | { type: "manual"; kpi: KraReviewKpi; component: KraReviewComponent }
  | { type: "na"; kpi: KraReviewKpi; component: KraReviewComponent }
  | { type: "gap"; blocker: KraReviewBlocker }
  | { type: "deduct" }
  | { type: "reverse"; application: KraReviewApplication };

type Spec = {
  title: string;
  text: string;
  submit: string;
  path: string;
  body: Record<string, unknown>;
  /** Client-side problems that keep the submit button disabled (field -> message). */
  problems: Record<string, string>;
};

const isNumber = (raw: string) => raw.trim() !== "" && Number.isFinite(Number(raw.trim()));
function range(raw: string, low: number, high: number, what: string): string | null {
  if (!isNumber(raw)) return `Enter ${what}.`;
  const n = Number(raw.trim());
  return n < low || n > high ? `Enter ${what} from ${low} to ${high}.` : null;
}

/** Round 3 (G-12): the month's own deduction cap (plan setting), 50 only when not reported. */
function capPct(month: KraReviewMonth): string {
  return month.deduction_cap?.limit_pct ?? "50";
}

export function ReviewActionDialog({
  month, action, onClose, onDone,
}: {
  month: KraReviewMonth;
  action: ReviewAction | null;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const mutation = useKraReviewAction(month.id);
  const [reason, setReason] = useState("");
  const [value, setValue] = useState("");
  const [decision, setDecision] = useState("");
  const [ruleId, setRuleId] = useState("");
  const [target, setTarget] = useState("");
  const [evidence, setEvidence] = useState("");

  useEffect(() => {
    if (!action) return;
    setReason("");
    setDecision("");
    setRuleId("");
    setTarget("");
    setEvidence("");
    setValue(action.type === "adjust" ? (action.kpi.points_before_deductions ?? action.kpi.auto_points ?? "")
      : action.type === "manual" ? (action.component.manual_achievement_pct ?? "") : "");
    mutation.reset();
  }, [action]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!action) return null;
  const rules = month.deduction_rules ?? [];
  const rule: KraReviewRule | undefined = rules.find((r) => String(r.id) === ruleId);
  const spec = buildSpec(month, action, { reason, value, decision, rule, target, evidence });
  const fields = mutation.error instanceof ApiError ? mutation.error.fields : {};
  const fieldError = (name: string) => fields[name]?.join(" ");
  const send = () =>
    mutation.mutate({ path: spec.path, body: { version: month.version, ...spec.body } }, {
      onSuccess: () => onDone(`${spec.submit}: saved.`),
    });
  const blocked = Object.keys(spec.problems).length > 0 || mutation.isPending;
  const needsReason = !["submit", "finalize"].includes(action.type);
  const reasonHelp = action.type === "na"
    ? `${reason.trim().length} / ${NA_REASON_MIN_LENGTH} characters minimum. Shown to HR / Admin and in exports; never to the employee.`
    : action.type === "reopen" ? "Required. Recorded in the audit history."
      : "Required. Recorded in the audit history.";

  return (
    <Dialog open onClose={mutation.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="review-action-title">
      <DialogTitle id="review-action-title">{spec.title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <DialogContentText>{spec.text}</DialogContentText>
          {mutation.error ? (
            <Alert severity="error" role="alert">
              {mutation.error instanceof ApiError ? mutation.error.message : "Something went wrong. Try again."}
              {mutation.error instanceof ApiError && mutation.error.status === 409 ? " The month has been reloaded; check it and try again." : ""}
            </Alert>
          ) : null}

          {action.type === "adjust" && (
            <TextField size="small" label="New KPI points (before deductions)" value={value} onChange={(e) => setValue(e.target.value)}
              inputProps={{ inputMode: "decimal" }} error={!!(fieldError("points") || (value && spec.problems.points))}
              helperText={fieldError("points") ?? spec.problems.points ?? `0 to ${weightPoints(action.kpi.weight)}. Automatic: ${points(action.kpi.auto_points)}.`} />
          )}
          {action.type === "manual" && (
            <TextField size="small" label="Achievement %" value={value} onChange={(e) => setValue(e.target.value)}
              inputProps={{ inputMode: "decimal" }} error={!!(fieldError("achievement_pct") || (value && spec.problems.achievement_pct))}
              helperText={fieldError("achievement_pct") ?? spec.problems.achievement_pct ?? "0 to 100; scored by the KPI's benchmark."} />
          )}
          {action.type === "gap" && (
            <TextField size="small" select label="Decision" value={decision} onChange={(e) => setDecision(String(e.target.value))}
              error={!!fieldError("decision")} helperText={fieldError("decision") ?? fieldError("occurrence")}>
              {GAP_DECISIONS.map(([code, text]) => <MenuItem key={code} value={code}>{text}</MenuItem>)}
            </TextField>
          )}
          {action.type === "deduct" && (
            <DeductionFields month={month} rules={rules} ruleId={ruleId} setRuleId={(id) => { setRuleId(id); setTarget(""); setValue(""); }}
              rule={rule} value={value} setValue={setValue} target={target} setTarget={setTarget}
              evidence={evidence} setEvidence={setEvidence} problems={spec.problems} fieldError={fieldError} />
          )}
          {needsReason && (
            <TextField label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} required
              error={!!fieldError("reason")} helperText={fieldError("reason") ?? reasonHelp} />
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
        <Button variant="contained" onClick={send} disabled={blocked}>
          {mutation.isPending ? "Saving…" : spec.submit}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function DeductionFields({
  month, rules, ruleId, setRuleId, rule, value, setValue, target, setTarget, evidence, setEvidence, problems, fieldError,
}: {
  month: KraReviewMonth; rules: KraReviewRule[]; ruleId: string; setRuleId: (id: string) => void; rule?: KraReviewRule;
  value: string; setValue: (v: string) => void; target: string; setTarget: (v: string) => void;
  evidence: string; setEvidence: (v: string) => void; problems: Record<string, string>;
  fieldError: (name: string) => string | undefined;
}) {
  const applicableKpis = month.kpis.filter((k) => !k.not_applicable);
  const components = applicableKpis.flatMap((k) => (k.components ?? [])
    .filter((c) => c.applicable).map((c) => ({ kpi: k, component: c })));
  return (
    <>
      <TextField size="small" select label="Deduction rule" value={ruleId} onChange={(e) => setRuleId(String(e.target.value))}
        error={!!fieldError("rule")} helperText={fieldError("rule") ?? (rules.length === 0 ? "This month's KPI plan has no deduction rules." : undefined)}>
        {rules.map((r) => (
          <MenuItem key={r.id} value={String(r.id)}>
            {r.name} · {SCOPE_LABEL[r.scope] ?? r.scope}{r.kind === "PERCENT_RANGE" ? ` · ${points(r.min_pct)}–${points(r.max_pct)}%` : " · band ceiling"}
          </MenuItem>
        ))}
      </TextField>
      {rule?.kind === "PERCENT_RANGE" && (
        <TextField size="small" label="Percentage" value={value} onChange={(e) => setValue(e.target.value)}
          inputProps={{ inputMode: "decimal" }} error={!!(fieldError("percent") || (value && problems.percent))}
          helperText={fieldError("percent") ?? problems.percent ?? `${points(rule.min_pct)} to ${points(rule.max_pct)}. All deductions together are capped at ${capPct(month)}% of the month's points.`} />
      )}
      {rule?.scope === "KPI" && (
        <TextField size="small" select label="KPI" value={target} onChange={(e) => setTarget(String(e.target.value))}
          error={!!fieldError("kpi")} helperText={fieldError("kpi")}>
          {applicableKpis.map((k) => <MenuItem key={k.kpi_id} value={String(k.kpi_id)}>{k.name}</MenuItem>)}
        </TextField>
      )}
      {rule?.scope === "COMPONENT" && (
        <TextField size="small" select label="Component" value={target} onChange={(e) => setTarget(String(e.target.value))}
          error={!!fieldError("component")} helperText={fieldError("component")}>
          {components.map(({ kpi, component }) => (
            <MenuItem key={component.component_id} value={String(component.component_id)}>{kpi.name} · {component.label}</MenuItem>
          ))}
        </TextField>
      )}
      <TextField size="small" label="Evidence (optional)" value={evidence} onChange={(e) => setEvidence(e.target.value)}
        error={!!fieldError("evidence")} helperText={fieldError("evidence") ?? "A reference HR / Admin can check later (ticket, file, date)."} />
    </>
  );
}

function buildSpec(
  month: KraReviewMonth,
  action: ReviewAction,
  input: { reason: string; value: string; decision: string; rule?: KraReviewRule; target: string; evidence: string },
): Spec {
  const reason = input.reason.trim();
  const problems: Record<string, string> = {};
  const needReason = () => { if (!reason) problems.reason = "Enter a reason."; };
  switch (action.type) {
    case "submit":
      return { title: "Submit for review", submit: "Submit for review", path: "submit/", body: {}, problems,
        text: "The month moves to Under review. Adjustments and deductions become possible; the month is no longer recalculated automatically." };
    case "finalize":
      return { title: "Finalize month", submit: "Finalize", path: "finalize/", body: {}, problems,
        text: `The final score (${points(month.scaled_total ?? null)} of 10, band ${month.band || "—"}) is locked and shown to the employee. Only an authorized reopen can change it.` };
    case "return":
      needReason();
      return { title: "Return for recalculation", submit: "Return for recalculation", path: "return/", body: { reason }, problems,
        text: "The month goes back to Calculated and is recalculated at once; existing adjustments and deductions are re-applied." };
    case "reopen":
      needReason();
      return { title: "Reopen finalized month", submit: "Reopen", path: "reopen/", body: { reason }, problems,
        text: "The month goes back to Under review. The finalized figures stay in the audit history." };
    case "adjust": {
      needReason();
      const issue = range(input.value, 0, Number(action.kpi.weight), "the KPI points");
      if (issue) problems.points = issue;
      return { title: `Adjust ${action.kpi.name}`, submit: "Save adjustment", path: `kpis/${action.kpi.kpi_id}/adjust/`,
        body: { points: input.value.trim(), reason }, problems,
        text: "Sets the KPI's points before deductions. Every adjustment is kept with its reason; the latest one counts." };
    }
    case "manual": {
      needReason();
      const issue = range(input.value, 0, 100, "an achievement %");
      if (issue) problems.achievement_pct = issue;
      return { title: `HR score · ${action.kpi.name} · ${action.component.label}`, submit: "Save score",
        path: `components/${action.component.component_id}/manual-entry/`, body: { achievement_pct: input.value.trim(), reason }, problems,
        text: "The achievement % is scored by the KPI's benchmark like any other achievement and survives recalculation." };
    }
    case "na":
      if (reason.length < NA_REASON_MIN_LENGTH) problems.reason = `At least ${NA_REASON_MIN_LENGTH} characters.`;
      return { title: `Mark not applicable · ${action.kpi.name} · ${action.component.label}`, submit: "Mark not applicable",
        path: `components/${action.component.component_id}/mark-na/`, body: { reason }, problems,
        text: "The component's weight leaves the month's applicable points and the score is rescaled to 10 points, so explain why it does not apply this month." };
    case "gap":
      needReason();
      if (!input.decision) problems.decision = "Choose a decision.";
      return { title: `Generation gap · ${action.blocker.component}`, submit: "Save decision", path: "gap-decisions/",
        body: { occurrence: action.blocker.occurrence_id, decision: input.decision, reason }, problems,
        text: "An expected occurrence was not generated. A confirmed system issue is excluded; if the employee was responsible it counts as missed." };
    case "deduct": {
      needReason();
      const rule = input.rule;
      const body: Record<string, unknown> = { reason, evidence: input.evidence.trim() };
      if (!rule) {
        problems.rule = "Choose a rule.";
      } else {
        body.rule = rule.id;
        if (rule.kind === "PERCENT_RANGE") {
          const issue = range(input.value, Number(rule.min_pct ?? 0), Number(rule.max_pct ?? 100), "a percentage");
          if (issue) problems.percent = issue;
          body.percent = input.value.trim();
        }
        if (rule.scope === "KPI") {
          if (!input.target) problems.kpi = "Choose the KPI.";
          body.kpi = input.target ? Number(input.target) : null;
        }
        if (rule.scope === "COMPONENT") {
          if (!input.target) problems.component = "Choose the component.";
          body.component = input.target ? Number(input.target) : null;
        }
      }
      return { title: "Apply deduction", submit: "Apply deduction", path: "deductions/", body, problems,
        text: `Applies a deduction rule of this month's KPI plan. Each rule keeps its own cap, and all deductions together never take more than ${capPct(month)}% of the month's points.` };
    }
    case "reverse":
      needReason();
      return { title: `Reverse deduction · ${action.application.rule_name}`, submit: "Reverse deduction",
        path: `deductions/${action.application.id}/reverse/`, body: { reason }, problems,
        text: "The deduction stops counting. The original record and this reversal both stay in the history." };
  }
}
