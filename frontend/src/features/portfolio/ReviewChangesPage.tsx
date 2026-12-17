/** Portfolio Package 3: the review screen while the redesign is on.
 * Order: (1) current holdings (reference only), (2) previous reviews and history, (3) recent activity,
 * (4) Portfolio Recommendations / Changes, (5) Nothing Changes (inside the editor). Workflow:
 * RM review -> Admin Accept All / Reject All -> one Operations task per section -> execution updates
 * holdings -> independent post-execution review by a different Operations employee. Every button comes
 * from the backend's capabilities; the Admin has no per-product decision and no execution controls. */
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableHead, TableRow,
  TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link as RouterLink, useNavigate, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { ClientHistoryContext } from "../clients/ClientHistoryContext";
import { ChangeSectionsEditor } from "./ChangeSectionsEditor";
import { ClientHoldingsPanel } from "./ClientHoldingsPanel";
import {
  portfolioChangesApi, type HistoryRevision, type PortfolioAccess, type ReviewChanges, type ReviewStatusNew, type Section, type TaskSummary,
} from "./changesApi";
import { changesKeys } from "./changesQueries";
import { formatAmount, formatMoney } from "./holdingsApi";

const STATUS_LABEL: Record<ReviewStatusNew, string> = {
  DRAFT: "Draft", SUBMITTED: "Submitted — waiting for the Admin's Accept All / Reject All", RECOMMENDED: "Recommended earlier — waiting for the Admin",
  RETURNED: "Rejected — correction needed", APPROVED: "Accepted", REJECTED: "Rejected",
};
const TASK_REVIEW_LABEL = { PENDING: "Review pending", SATISFACTORY: "Review satisfactory", EXCEPTION_RAISED: "Review exception raised" } as const;

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Box component="section" aria-label={title} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
      <Typography variant="h2" component="h2" sx={{ fontSize: "1.1rem", mb: 1 }}>{title}</Typography>
      {children}
    </Box>
  );
}

export function SectionsReadOnly({ sections }: { sections: Section[] }) {
  if (sections.length === 0) return <Typography variant="body2" color="text.secondary">No product sections.</Typography>;
  return (
    <Stack spacing={1.5}>
      {sections.map((s) => (
        <Box key={s.id} component="section" aria-label={s.area_label} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 1.5 }}>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <Typography variant="h3" component="h3">{s.area_label}</Typography>
            {s.action_label && <Chip size="small" color="primary" variant="outlined" label={s.action_label} />}
          </Stack>
          <Table size="small" aria-label={`${s.area_label} details`}>
            <TableBody>
              {s.action !== "SIP_STOP" && <TableRow><TableCell component="th" scope="row">Existing Product</TableCell>
                <TableCell>{s.existing ? `${s.existing.product_name} — ${s.existing.identifier_label} — ${formatAmount(s.existing.amount)}` : "No Existing Product"}</TableCell></TableRow>}
              {s.stop_target && <TableRow><TableCell component="th" scope="row">SIP to stop</TableCell>
                <TableCell>{s.stop_target.product_name} — {s.stop_target.amount === null ? "Amount unavailable" : `${formatMoney(s.stop_target.amount)}/month`}</TableCell></TableRow>}
              {!s.action && <TableRow><TableCell component="th" scope="row">Recommended / New Product</TableCell>
                <TableCell>{s.product_display}{!s.product && s.manual_product_name && " (entered manually)"}</TableCell></TableRow>}
              <TableRow><TableCell component="th" scope="row">Product Category</TableCell><TableCell>{s.category.name}</TableCell></TableRow>
              {s.action !== "SIP_STOP" && <TableRow><TableCell component="th" scope="row">Amount</TableCell><TableCell>{formatAmount(s.amount)}</TableCell></TableRow>}
              <TableRow><TableCell component="th" scope="row">Reason for Change</TableCell><TableCell>{s.reason}</TableCell></TableRow>
              <TableRow><TableCell component="th" scope="row">Reference / Evidence</TableCell><TableCell>{s.evidence_reference}</TableCell></TableRow>
            </TableBody>
          </Table>
        </Box>
      ))}
    </Stack>
  );
}

function RevisionView({ rev }: { rev: Pick<HistoryRevision, "confirms_no_change" | "notes" | "sections"> }) {
  return (
    <Stack spacing={1}>
      {rev.confirms_no_change && <Typography variant="body2"><strong>Nothing Changes.</strong> Reason: {rev.notes}</Typography>}
      {!rev.confirms_no_change && <SectionsReadOnly sections={rev.sections} />}
      {!rev.confirms_no_change && rev.notes && <Typography variant="body2">Notes: {rev.notes}</Typography>}
    </Stack>
  );
}

const REJECT_REFRESH_REASON = "Please refresh this review against the client's current holdings and resubmit.";
const BASELINE_MESSAGE = {
  STALE: "The client's holdings baseline was replaced after this review was submitted, so it cannot be accepted. Reject it so the RM can refresh it.",
  MISSING: "This review was submitted before the baseline safeguard, so no baseline reference was recorded and it cannot be accepted. Reject it so the RM can refresh it.",
} as const;

/** The RM retries a cancelled task: the server adds a linked section to the client's open draft review (or opens one);
 * the RM then corrects and submits it, and the Admin must Accept All again. Shown only when the server says can_retry. */
function RetryButton({ taskId }: { taskId: number }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.retryTask(taskId),
    onSuccess: (data) => {
      qc.setQueryData(changesKeys.review(data.review_id), data.changes);
      void qc.invalidateQueries({ queryKey: ["portfolio-changes"] });
      void qc.invalidateQueries({ queryKey: ["portfolio-review"] });
      navigate(`/clients/reviews/${data.review_id}`);
    },
  });
  return (
    <Stack spacing={0.5} sx={{ alignItems: "flex-start", mt: 0.5 }}>
      <ApiErrorAlert error={run.error} />
      <Button size="small" variant="outlined" disabled={run.isPending} onClick={() => run.mutate()}>Retry</Button>
    </Stack>
  );
}

function TasksTable({ tasks, linked }: { tasks: TaskSummary[]; linked: boolean }) {
  return (
    <Table size="small" aria-label="Operations tasks">
      <TableHead><TableRow><TableCell>Area</TableCell><TableCell>Product</TableCell><TableCell>Progress</TableCell></TableRow></TableHead>
      <TableBody>
        {tasks.map((t) => (
          <TableRow key={t.id}>
            <TableCell>{linked ? <RouterLink to={`/portfolio-changes/${t.id}`}>{t.area_label}</RouterLink> : t.area_label}
              {t.action_label && <Chip size="small" variant="outlined" sx={{ ml: 1 }} label={t.action_label} />}</TableCell>
            <TableCell>{t.product_display}
              {t.retry_of && <Typography variant="caption" display="block">Retry of task #{t.retry_of.id}</Typography>}
              {(t.retried_by ?? []).map((r) => <Typography key={r.id} variant="caption" display="block">Retried by task #{r.id}</Typography>)}
            </TableCell>
            <TableCell><Stack direction="row" spacing={0.5}>
              <Chip size="small" color={t.status === "EXECUTED" ? "success" : t.status === "CANCELLED" ? "error" : "default"}
                label={t.status === "EXECUTED" ? "Executed" : t.status === "CANCELLED" ? "Cancelled" : "Execution pending"} />
              {t.review_status && <Chip size="small" variant="outlined" label={TASK_REVIEW_LABEL[t.review_status]} />}
              {t.escalation_open && <Chip size="small" color="warning" label="Escalation open" />}
            </Stack>
              {t.status === "CANCELLED" && t.cancellation && (
                <Typography variant="body2" component="div" aria-label={`Cancellation of task ${t.id}`} sx={{ mt: 0.5 }}>
                  Cancellation reason: {t.cancellation.reason}
                  {t.cancellation.decision_note && <><br />Admin decision note: {t.cancellation.decision_note}</>}
                  {t.cancellation.decided_by_name && <><br />Decided by {t.cancellation.decided_by_name}{t.cancellation.decided_at && ` on ${t.cancellation.decided_at.slice(0, 10)}`}</>}
                </Typography>
              )}
              {t.status === "CANCELLED" && t.can_retry && <RetryButton taskId={t.id} />}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function DecisionDialog({ review, kind, initialText = "", onClose }: { review: ReviewChanges; kind: "accept" | "reject"; initialText?: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState(initialText);
  const accept = kind === "accept";
  const run = useMutation({
    mutationFn: () => (accept
      ? portfolioChangesApi.acceptAll(review.review_id, { review_version: review.review_version, remarks: text.trim() })
      : portfolioChangesApi.rejectAll(review.review_id, { review_version: review.review_version, reason: text.trim() })),
    onSuccess: (data) => { qc.setQueryData(changesKeys.review(review.review_id), data); onClose(); },
    onSettled: () => Promise.all([qc.invalidateQueries({ queryKey: ["portfolio-review", review.review_id] }),
      qc.invalidateQueries({ queryKey: ["portfolio-review-queue"] }), qc.invalidateQueries({ queryKey: ["portfolio-changes", "tasks"] })]),
  });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="decision-title">
      <DialogTitle id="decision-title">{accept ? "Accept All" : "Reject All"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Alert severity="info">
            {accept ? "Accepting applies to the whole proposal: Operations then receives one task per product section."
              : "Rejecting applies to the whole proposal. The RM sees your reason and can start a correction."}
          </Alert>
          <TextField label={accept ? "Remarks" : "Reason for rejecting"} value={text} onChange={(e) => setText(e.target.value)} multiline minRows={2} />
          <ApiErrorAlert error={run.error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color={accept ? "primary" : "warning"} disabled={run.isPending || !text.trim()} onClick={() => run.mutate()}>
          {accept ? "Confirm Accept All" : "Confirm Reject All"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function Body({ review, access }: { review: ReviewChanges; access: PortfolioAccess }) {
  const qc = useQueryClient();
  const [pending, setPending] = useState<"accept" | "reject" | null>(null);
  const caps = review.capabilities;
  const rev = review.current_revision;
  const lastDecision = review.history.find((h) => h.decision)?.decision ?? null;
  const revise = useMutation({
    mutationFn: () => portfolioChangesApi.revise(review.review_id, review.review_version),
    onSuccess: (data) => qc.setQueryData(changesKeys.review(review.review_id), data),
    onSettled: () => qc.invalidateQueries({ queryKey: ["portfolio-review", review.review_id] }),
  });
  const baselineStatus = review.baseline_status ?? null;
  const baselineBlocked = (baselineStatus === "STALE" || baselineStatus === "MISSING") && !caps.can_accept_all && caps.can_reject_all;
  const opsLinks = access.can_execute || access.can_independent_review;
  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="h2" component="h1">Portfolio review — <RouterLink to={`/clients/${review.client_id}`}>client</RouterLink></Typography>
        <Chip label={STATUS_LABEL[review.status]} color={review.status === "APPROVED" ? "success" : review.status === "RETURNED" ? "warning" : "info"} />
      </Stack>
      <Alert severity="info" icon={false}>
        How it works: RM Portfolio Review, then the Admin's Accept All or Reject All, then one Operations task per product change. A
        successful execution updates the client's holdings, and a different Operations employee then reviews it independently.
      </Alert>

      <Block title="1. Current Portfolio Holdings">
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>For reference only; it changes only when Operations executes a change.</Typography>
        <ClientHoldingsPanel clientId={review.client_id} fallback={<Typography variant="body2">Verified holdings are not available for this client.</Typography>} />
      </Block>
      <Block title="2. Previous Portfolio Reviews & history · 3. Recent relevant activity">
        <ClientHistoryContext clientId={review.client_id} currentReviewId={review.review_id} />
      </Block>

      {(review.status === "RETURNED" || review.status === "REJECTED") && lastDecision && (
        <Alert severity="warning" aria-label="Rejection reason">
          <strong>Rejected by {lastDecision.actor_name}:</strong> {lastDecision.comment}
        </Alert>
      )}
      {review.status === "APPROVED" && <Alert severity="success">Accepted. Operations tasks were created for each product section.</Alert>}

      <Block title="4. Portfolio Recommendations / Changes">
        {caps.can_edit
          ? <ChangeSectionsEditor key={rev.number} review={review} access={access} />
          : (
            <Stack spacing={1}>
              <Chip size="small" sx={{ alignSelf: "flex-start" }} label={`Revision ${rev.number}${rev.status === "SUBMITTED" ? " — submitted" : " — draft"}`} />
              <RevisionView rev={rev} />
            </Stack>
          )}
        {caps.can_revise && (
          <Button variant="contained" sx={{ mt: 2 }} disabled={revise.isPending} onClick={() => revise.mutate()}>Start correction</Button>
        )}
        <ApiErrorAlert error={revise.error} />
      </Block>

      {(caps.can_accept_all || caps.can_reject_all) && (
        <Block title="Admin decision">
          <Typography variant="body2" sx={{ mb: 1 }}>The decision applies to the whole proposal; there are no per-product decisions.</Typography>
          {baselineBlocked && baselineStatus && <Alert severity="warning" sx={{ mb: 1 }}>{BASELINE_MESSAGE[baselineStatus as "STALE" | "MISSING"]}</Alert>}
          <Stack direction="row" spacing={1}>
            {baselineBlocked && <Button variant="contained" disabled>Accept All</Button>}
            {caps.can_accept_all && <Button variant="contained" onClick={() => setPending("accept")}>Accept All</Button>}
            {caps.can_reject_all && <Button variant="outlined" color="warning" onClick={() => setPending("reject")}>Reject All</Button>}
          </Stack>
        </Block>
      )}

      {review.tasks.length > 0 && <Block title="Operations tasks"><TasksTable tasks={review.tasks} linked={opsLinks} /></Block>}

      {review.history.length > 0 && (
        <Block title="Earlier revisions and decisions">
          <Stack spacing={2}>
            {review.history.map((h) => (
              <Box key={h.number} component="section" aria-label={`Revision ${h.number}`}>
                <Typography variant="subtitle2">Revision {h.number}{h.submitted_at && ` — submitted ${h.submitted_at.slice(0, 10)}`}</Typography>
                <RevisionView rev={h} />
                {h.decision && <Typography variant="body2" sx={{ mt: 1 }}><strong>{h.decision.actor_name}</strong> — {h.decision.action}: {h.decision.comment}</Typography>}
              </Box>
            ))}
          </Stack>
        </Block>
      )}
      {pending && <DecisionDialog review={review} kind={pending} initialText={pending === "reject" && baselineBlocked ? REJECT_REFRESH_REASON : ""} onClose={() => setPending(null)} />}
    </Stack>
  );
}

/** The redesigned review screen; the caller has already established that the feature is on. */
export function ReviewChangesPage({ access }: { access: PortfolioAccess }) {
  const id = Number(useParams().id);
  const review = useQuery({ queryKey: changesKeys.review(id), queryFn: () => portfolioChangesApi.get(id) });
  if (review.isError) return <ApiErrorAlert error={review.error} />;
  if (!review.data) return <Typography>Loading…</Typography>;
  return <Body review={review.data} access={access} />;
}
