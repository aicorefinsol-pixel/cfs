/** Single-Admin workflow (31 Oct 2026): one portfolio review as a change proposal.
 * The proposer (the client's RM, or a non-Boss Admin) drafts per-metric changes with a reason
 * each and submits; any authorized non-Boss Admin accepts it, or returns it for changes with a
 * reason and a suggestion for each metric to correct. The RM edits and resubmits. The Boss has no
 * part in the workflow. Official values change only at acceptance. Reviews recommended before
 * this workflow can still be accepted or returned. Every button here comes from the backend's
 * capabilities - the server re-checks every action. */
import {
  Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ClientContextPanel } from "./ClientContextPanel";
import { ClientHistoryContext } from "./ClientHistoryContext";
import { clientsApi } from "../../api/endpoints";
import type {
  MetricState, PortfolioMetric, PortfolioReviewDetail, PortfolioRow, ProposalLine, ProposalLineInput, ReviewDecision, ReviewStatus,
} from "../../api/types";
import { istToday } from "../../app/businessDate";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { ReviewRedemptionItems } from "../redemptions/ReviewRedemptionItems";
import { portfolioKeys } from "../redemptions/portfolioQueries";
import { portfolioChangesApi } from "../portfolio/changesApi";
import { changesKeys, usePortfolioAccess } from "../portfolio/changesQueries";
import { ReviewChangesPage } from "../portfolio/ReviewChangesPage";

export const REVIEW_STATUS_LABEL: Record<ReviewStatus, string> = {
  DRAFT: "Draft",
  SUBMITTED: "Submitted — waiting for an Admin's decision",
  RECOMMENDED: "Recommended earlier — waiting for an Admin's decision",
  RETURNED: "Returned for changes",
  APPROVED: "Accepted",
  REJECTED: "Rejected (earlier workflow)",
};
const STATE_LABEL: Record<string, string> = { KNOWN: "Known", UNKNOWN: "Unknown", NOT_APPLICABLE: "Not applicable", "": "Not recorded" };
const ACTION_LABEL: Record<ReviewDecision["action"], string> = {
  RECOMMEND: "Recommended (earlier workflow)", RETURN: "Returned for changes", APPROVE: "Accepted", REJECT: "Rejected (earlier workflow)",
};
const FREQUENCIES = ["MONTHLY", "QUARTERLY", "HALF_YEARLY", "ANNUAL"];
const inr = (v: string | null) => (v === null ? "—" : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);

function valueText(state: string, amount: string | null, entered?: string | null, frequency?: string) {
  if (state !== "KNOWN") return STATE_LABEL[state] ?? state;
  return `${inr(amount)}${frequency ? ` (entered ${inr(entered ?? null)} ${frequency.replace("_", "-").toLowerCase()})` : ""}`;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <Card variant="outlined" component="section" aria-label={title}><CardContent>
    <Typography variant="overline" color="text.secondary" component="h2">{title}</Typography>{children}</CardContent></Card>;
}

// --- the proposer's draft ------------------------------------------------------------------------

interface EditLine { on: boolean; state: MetricState; amount: string; frequency: string; as_of_date: string; reason: string; evidence: string }

function initialLines(official: PortfolioRow[], lines: ProposalLine[]): Record<string, EditLine> {
  const byMetric = Object.fromEntries(lines.map((l) => [l.metric, l]));
  return Object.fromEntries(official.map((row) => {
    const l = byMetric[row.metric];
    return [row.metric, l ? {
      on: true, state: l.new_state, amount: (l.new_source_frequency ? l.new_source_amount : l.new_amount) ?? "",
      frequency: l.new_source_frequency || "ANNUAL", as_of_date: l.new_as_of_date, reason: l.reason, evidence: l.evidence_reference,
    } : {
      on: false, state: row.recorded ? row.state : "KNOWN",
      amount: (row.metric === "INSURANCE_PREMIUM" ? row.entered_amount : row.amount) ?? "",
      frequency: row.entered_frequency || "ANNUAL", as_of_date: istToday(), reason: "", evidence: "",
    }];
  }));
}

function toInput(metric: PortfolioMetric, l: EditLine): ProposalLineInput {
  return {
    metric, state: l.state, as_of_date: l.as_of_date, reason: l.reason, evidence_reference: l.evidence,
    amount: l.state === "KNOWN" ? l.amount : null,
    frequency: metric === "INSURANCE_PREMIUM" && l.state === "KNOWN" ? l.frequency : "",
  };
}

function DraftEditor({ review }: { review: PortfolioReviewDetail }) {
  const qc = useQueryClient();
  const draft = review.revisions.find((r) => r.status === "DRAFT");
  const [lines, setLines] = useState(() => initialLines(review.official, draft?.lines ?? []));
  const [noChange, setNoChange] = useState(!!draft?.confirms_no_change);
  const [notes, setNotes] = useState(draft?.notes ?? "");
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    setLines(initialLines(review.official, draft?.lines ?? []));
    setNoChange(!!draft?.confirms_no_change);
    setNotes(draft?.notes ?? "");
  }, [draft?.id, draft?.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const chosen = review.official.filter((row) => lines[row.metric]?.on);
  const body = () => ({
    version: draft?.version ?? 1, notes, confirms_no_change: noChange,
    lines: chosen.map((row) => toInput(row.metric, lines[row.metric])),
  });
  // the redemption items (and whether they can still be declared) depend on the round's state
  const refresh = () => Promise.all([qc.invalidateQueries({ queryKey: ["portfolio-review", review.id] }),
    qc.invalidateQueries({ queryKey: portfolioKeys.reviewItems(review.id) })]);
  const save = useMutation({ mutationFn: () => clientsApi.saveDraft(review.id, body()), onSettled: refresh });
  const submit = useMutation({
    mutationFn: async () => {
      const saved = await clientsApi.saveDraft(review.id, body());
      return clientsApi.submitReview(review.id, saved.version);
    },
    onSuccess: async () => { setConfirming(false); await qc.invalidateQueries({ queryKey: ["client", review.client] }); },
    onSettled: refresh,
  });
  const error = save.error ?? submit.error;
  const fieldErr = (metric: string, f: string) => (error instanceof ApiError ? error.fields?.[`lines.${metric}.${f}`]?.join(" ") : undefined);
  const set = (metric: string, patch: Partial<EditLine>) => setLines({ ...lines, [metric]: { ...lines[metric], ...patch } });
  const missingReason = chosen.some((row) => !lines[row.metric].reason.trim());
  const nothing = chosen.length === 0 && !noChange;
  return (
    <Section title="Proposed changes">
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        Choose the values that change and give the reason for each. Nothing official changes until an Admin accepts the
        proposal.
      </Typography>
      <Stack spacing={1.5}>
        {review.official.map((row) => {
          const l = lines[row.metric];
          return (
            <Box key={row.metric} component="fieldset" aria-label={`Proposal for ${row.label}`} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 1.5, m: 0 }}>
              <FormControlLabel control={<Checkbox checked={l.on} disabled={noChange} onChange={(e) => set(row.metric, { on: e.target.checked })} />}
                label={`${row.label} — official now: ${row.recorded ? valueText(row.state, row.amount, row.entered_amount, row.entered_frequency) : "not recorded"}`} />
              {l.on && (
                <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ mt: 1 }}>
                  <TextField select size="small" label="Proposed state" value={l.state} onChange={(e) => set(row.metric, { state: e.target.value as MetricState })} sx={{ minWidth: 150 }}>
                    {["KNOWN", "UNKNOWN", "NOT_APPLICABLE"].map((s) => <MenuItem key={s} value={s}>{STATE_LABEL[s]}</MenuItem>)}
                  </TextField>
                  {l.state === "KNOWN" && <TextField size="small" label={row.metric === "INSURANCE_PREMIUM" ? "Premium amount (₹)" : "Amount (₹)"} value={l.amount}
                    onChange={(e) => set(row.metric, { amount: e.target.value })} error={!!fieldErr(row.metric, "amount")} helperText={fieldErr(row.metric, "amount") ?? "0 is allowed"} />}
                  {l.state === "KNOWN" && row.metric === "INSURANCE_PREMIUM" && (
                    <TextField select size="small" label="Premium frequency" value={l.frequency} onChange={(e) => set(row.metric, { frequency: e.target.value })}
                      error={!!fieldErr(row.metric, "frequency")} helperText={fieldErr(row.metric, "frequency")}>
                      {FREQUENCIES.map((f) => <MenuItem key={f} value={f}>{f.replace("_", "-").toLowerCase()}</MenuItem>)}
                    </TextField>
                  )}
                  <TextField size="small" type="date" label="As of" value={l.as_of_date} onChange={(e) => set(row.metric, { as_of_date: e.target.value })}
                    slotProps={{ inputLabel: { shrink: true } }} error={!!fieldErr(row.metric, "as_of_date")} helperText={fieldErr(row.metric, "as_of_date")} />
                  <TextField size="small" required label={`Reason for ${row.label}`} value={l.reason} onChange={(e) => set(row.metric, { reason: e.target.value })}
                    error={!!fieldErr(row.metric, "reason")} helperText={fieldErr(row.metric, "reason")} sx={{ flex: 1 }} />
                  <TextField size="small" label="Evidence reference" value={l.evidence} onChange={(e) => set(row.metric, { evidence: e.target.value })}
                    helperText="Statement, CAS, e-mail…" />
                </Stack>
              )}
            </Box>
          );
        })}
        <FormControlLabel control={<Checkbox checked={noChange} disabled={chosen.length > 0} onChange={(e) => setNoChange(e.target.checked)} />}
          label="Nothing changes — I confirm the official values are correct" />
        <TextField size="small" label="Notes for the reviewers (optional)" value={notes} onChange={(e) => setNotes(e.target.value)} multiline minRows={2} />
        {error instanceof ApiError && <ApiErrorAlert error={error} />}
        <Stack direction="row" spacing={1}>
          <Button variant="outlined" disabled={save.isPending || missingReason} onClick={() => save.mutate()}>Save draft</Button>
          <Button variant="contained" disabled={submit.isPending || missingReason || nothing} onClick={() => setConfirming(true)}>Submit to the Admin…</Button>
        </Stack>
        {missingReason && <Typography variant="caption" color="error">Every changed value needs its reason.</Typography>}
      </Stack>
      <Dialog open={confirming} onClose={() => setConfirming(false)} fullWidth maxWidth="sm" aria-labelledby="submit-proposal-title">
        <DialogTitle id="submit-proposal-title">Submit this proposal?</DialogTitle>
        <DialogContent>
          {chosen.length === 0 ? <Typography>No value changes: you confirm the official values.</Typography> : (
            <Table size="small" aria-label="Changes to submit">
              <TableHead><TableRow><TableCell>Metric</TableCell><TableCell>Official now</TableCell><TableCell>Proposed</TableCell></TableRow></TableHead>
              <TableBody>{chosen.map((row) => {
                const l = lines[row.metric];
                return (
                  <TableRow key={row.metric}>
                    <TableCell>{row.label}</TableCell>
                    <TableCell>{row.recorded ? valueText(row.state, row.amount, row.entered_amount, row.entered_frequency) : "Not recorded"}</TableCell>
                    <TableCell>{l.state === "KNOWN" ? inr(l.amount || null) : STATE_LABEL[l.state]}</TableCell>
                  </TableRow>
                );
              })}</TableBody>
            </Table>
          )}
          <Typography variant="caption" color="text.secondary">Once submitted, this round can no longer be changed; a correction becomes a new round.</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirming(false)}>Cancel</Button>
          <Button variant="contained" disabled={submit.isPending} onClick={() => submit.mutate()}>Submit</Button>
        </DialogActions>
      </Dialog>
    </Section>
  );
}

// --- Admin decisions -----------------------------------------------------------------

type Pending = "return" | "accept" | null;

function DecisionDialog({ review, kind, onClose }: { review: PortfolioReviewDetail; kind: Exclude<Pending, null>; onClose: () => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [fieldComments, setFieldComments] = useState<Record<string, string>>({});
  const run = useMutation({
    mutationFn: () => {
      if (kind === "return") {
        const suggestions = Object.fromEntries(Object.entries(fieldComments).filter(([, c]) => c.trim()));
        return clientsApi.returnReview(review.id, { version: review.version, reason: text, field_comments: suggestions });
      }
      return clientsApi.decideReview(review.id, review.version, "APPROVED", text);
    },
    onSuccess: () => onClose(),
    onSettled: async () => {
      await qc.invalidateQueries({ queryKey: ["portfolio-review", review.id] });
      await qc.invalidateQueries({ queryKey: portfolioKeys.reviewItems(review.id) });
      await qc.invalidateQueries({ queryKey: ["portfolio-review-queue"] });
      await qc.invalidateQueries({ queryKey: ["client", review.client] });
    },
  });
  const title = { return: "Return for changes", accept: "Accept the proposal" }[kind];
  const label = { return: "Reason for returning", accept: "Reason for accepting" }[kind];
  const isReturn = kind === "return";
  const submittedRounds = review.revisions.filter((x) => x.status === "SUBMITTED");
  const metrics = (submittedRounds.slice(-1)[0]?.lines ?? []).map((l) => l.metric);
  const hasSuggestion = Object.values(fieldComments).some((c) => c.trim());
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="review-decision-title">
      <DialogTitle id="review-decision-title">{title}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        {kind === "accept" && <Alert severity="info">Accepting applies every proposed change to the official portfolio at once.</Alert>}
        <TextField label={label} required value={text} onChange={(e) => setText(e.target.value)} multiline minRows={2} />
        {isReturn && <Typography variant="body2">Suggest a correction for each metric that needs changing; leave the others empty.</Typography>}
        {isReturn && metrics.map((m) => (
          <TextField key={m} size="small" label={`Suggested correction for ${m}`} value={fieldComments[m] ?? ""}
            onChange={(e) => setFieldComments({ ...fieldComments, [m]: e.target.value })} />
        ))}
        {isReturn && !hasSuggestion && <Typography variant="caption" color="text.secondary">At least one metric needs a suggested correction.</Typography>}
        <ApiErrorAlert error={run.error} />
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={run.isPending || !text.trim() || (isReturn && !hasSuggestion)}
          onClick={() => run.mutate()}>{{ return: "Return for changes", accept: "Accept" }[kind]}</Button>
      </DialogActions>
    </Dialog>
  );
}

function ComparisonTable({ review, lines, caption }: { review: PortfolioReviewDetail; lines: ProposalLine[]; caption: string }) {
  const official = Object.fromEntries(review.official.map((r) => [r.metric, r]));
  return (
    <Table size="small" aria-label={caption}>
      <TableHead><TableRow>
        <TableCell>Metric</TableCell><TableCell>At submission</TableCell><TableCell>Official now</TableCell><TableCell>Proposed</TableCell><TableCell>Reason</TableCell><TableCell>Evidence</TableCell>
      </TableRow></TableHead>
      <TableBody>{lines.map((l) => {
        const now = official[l.metric];
        return (
          <TableRow key={l.metric}>
            <TableCell>{now?.label ?? l.metric}</TableCell>
            <TableCell>{valueText(l.old_state, l.old_amount, l.old_source_amount, l.old_source_frequency)}</TableCell>
            <TableCell>{now?.recorded ? valueText(now.state, now.amount, now.entered_amount, now.entered_frequency) : "Not recorded"}</TableCell>
            <TableCell><strong>{valueText(l.new_state, l.new_amount, l.new_source_amount, l.new_source_frequency)}</strong> <Typography variant="caption" component="span">as of {l.new_as_of_date}</Typography></TableCell>
            <TableCell>{l.reason}</TableCell>
            <TableCell>{l.evidence_reference || "—"}</TableCell>
          </TableRow>
        );
      })}</TableBody>
    </Table>
  );
}

function LegacyPortfolioReviewDetailPage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const [pending, setPending] = useState<Pending>(null);
  const review = useQuery({ queryKey: ["portfolio-review", id], queryFn: () => clientsApi.reviewDetail(id) });
  const revise = useMutation({
    mutationFn: () => clientsApi.reviseReview(id, review.data?.version ?? 0),
    onSettled: () => Promise.all([qc.invalidateQueries({ queryKey: ["portfolio-review", id] }),
      qc.invalidateQueries({ queryKey: portfolioKeys.reviewItems(id) })]),
  });
  const r = review.data;
  const submitted = useMemo(() => (r?.revisions ?? []).filter((x) => x.status === "SUBMITTED"), [r]);
  if (review.isError) return <ApiErrorAlert error={review.error} />;
  if (!r) return <Typography>Loading…</Typography>;
  const caps = r.capabilities;
  const latest = submitted.slice(-1)[0];
  const lastReturn = [...r.decisions].reverse().find((d) => d.action === "RETURN");
  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="h2" component="h1">Portfolio review — <RouterLink to={`/clients/${r.client}`}>{r.client_code}</RouterLink></Typography>
        <Chip label={REVIEW_STATUS_LABEL[r.status]} color={r.status === "APPROVED" ? "success" : r.status === "REJECTED" ? "default" : r.status === "RETURNED" ? "warning" : "info"} />
      </Stack>
      <Typography variant="body2" color="text.secondary">
        Review date {r.review_date} · proposed by {r.proposer_name || "—"}{r.submitted_at && <> · last submitted <DateTimeText value={r.submitted_at} /></>}
      </Typography>
      {r.stale && (
        <Alert severity="warning">
          The official portfolio changed after this proposal was submitted. It cannot be accepted as it is: return it so that the
          proposer compares it again.
        </Alert>
      )}
      {r.status === "RETURNED" && lastReturn && (
        <Alert severity="warning" aria-label="Return comments">
          <strong>Returned for changes by {lastReturn.actor}:</strong> {lastReturn.comment}
          {Object.keys(lastReturn.field_comments).length > 0
            ? (
              <ul aria-label="Suggested corrections" style={{ margin: "4px 0 0", paddingLeft: 20 }}>
                {Object.entries(lastReturn.field_comments).map(([m, c]) => <li key={m}><strong>{m}:</strong> {c}</li>)}
              </ul>
            )
            : lastReturn.recommendation && <div><strong>To correct:</strong> {lastReturn.recommendation}</div>}
        </Alert>
      )}
      {r.status === "APPROVED" && <Alert severity="success">Accepted{r.decision_remarks && `: ${r.decision_remarks}`}. The official portfolio was updated.</Alert>}
      {r.status === "REJECTED" && <Alert severity="info">Rejected (earlier workflow): {r.decision_remarks}. Nothing was changed.</Alert>}

      {latest && (
        <Section title="Submitted proposal">
          {latest.number > 1 && <Chip size="small" color="info" label={`Resubmission — round ${latest.number}`} sx={{ mb: 1 }} />}
          {latest.confirms_no_change && latest.lines.length === 0
            ? <Typography variant="body2">No value changes: the proposer confirmed the official values.</Typography>
            : <ComparisonTable review={r} lines={latest.lines} caption="Proposed changes" />}
          {latest.notes && <Typography variant="body2" sx={{ mt: 1 }}>Notes: {latest.notes}</Typography>}
        </Section>
      )}
      {!latest && r.revisions.length === 0 && r.status !== "DRAFT" && (
        <Alert severity="info">A review submitted before the proposal workflow: it proposes no value changes.</Alert>
      )}

      <ClientHistoryContext clientId={r.client} currentReviewId={r.id} />

      <ClientContextPanel clientId={r.client} />

      <ReviewRedemptionItems reviewId={r.id} isCorrection={r.revisions.length > 1} />

      {caps?.can_edit_draft && <DraftEditor review={r} />}
      {caps?.can_revise && (
        <Button variant="contained" sx={{ alignSelf: "flex-start" }} disabled={revise.isPending} onClick={() => revise.mutate()}>Start a correction</Button>
      )}
      <ApiErrorAlert error={revise.error} />

      {(caps?.can_accept || caps?.can_return) && (
        <Section title="Decision">
          <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap" }}>
            {caps.can_accept && <Button variant="contained" disabled={r.stale} onClick={() => setPending("accept")}>Accept</Button>}
            {caps.can_return && <Button variant="outlined" color="warning" onClick={() => setPending("return")}>Return for changes</Button>}
          </Stack>
          {caps.can_accept && r.stale && <Typography variant="caption" color="warning.main">Accepting is disabled while the proposal is stale.</Typography>}
        </Section>
      )}

      <Section title="History">
        <Stack spacing={1}>
          {r.revisions.map((rev) => (
            <Box key={rev.id} aria-label={`Round ${rev.number}`} component="div">
              <Typography variant="body2"><strong>Round {rev.number}</strong> — {rev.status === "DRAFT" ? "draft" : <>submitted by {rev.submitted_by} {rev.submitted_at && <DateTimeText value={rev.submitted_at} />}</>}</Typography>
              {rev.lines.map((l) => (
                <Typography key={l.metric} variant="caption" display="block">
                  {l.metric}: {valueText(l.old_state, l.old_amount)} → {valueText(l.new_state, l.new_amount, l.new_source_amount, l.new_source_frequency)} — {l.reason}
                </Typography>
              ))}
              {rev.confirms_no_change && <Typography variant="caption" display="block">No value changes (confirmed).</Typography>}
            </Box>
          ))}
          {r.decisions.map((d) => (
            <Typography key={d.id} variant="body2">
              <DateTimeText value={d.created_at} /> · {d.stage === "BOSS" ? "Boss (earlier workflow)" : "Admin"} {d.actor}: <strong>{ACTION_LABEL[d.action]}</strong> — {d.comment}
              {d.recommendation && ` (${d.recommendation})`}
              {Object.entries(d.field_comments ?? {}).map(([m, c]) => <span key={m} style={{ display: "block", marginLeft: 16 }}>{m}: {c}</span>)}
            </Typography>
          ))}
        </Stack>
      </Section>
      {pending && <DecisionDialog review={r} kind={pending} onClose={() => setPending(null)} />}
    </Stack>
  );
}

/** While the portfolio redesign is on (GET portfolio-reviews/access/ answers) the new proposal screen is
 * used; a 404 (or any failure to ask) keeps the single-Admin metric-line screen above exactly as it was. */
export function PortfolioReviewDetailPage() {
  const access = usePortfolioAccess();
  const id = Number(useParams().id);
  const enabled = access.data?.enabled === true;
  // a review that already holds official-metric lines keeps the metric-line screen (and its decisions)
  const changes = useQuery({ queryKey: changesKeys.review(id), queryFn: () => portfolioChangesApi.get(id), enabled });
  if (access.isPending || (enabled && changes.isPending)) return <Typography>Loading…</Typography>;
  if (enabled && access.data && !changes.data?.uses_metric_lines) return <ReviewChangesPage access={access.data} />;
  return <LegacyPortfolioReviewDetailPage />;
}
