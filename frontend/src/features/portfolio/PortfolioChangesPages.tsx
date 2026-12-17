/** Portfolio Package 3, Operations: the "Portfolio Changes" queue (one task per accepted product-change section)
 * and the task page with its execution form, result, mandate tasks and event history. A successful execution
 * updates the client's holdings immediately; the independent post-execution review is a separate step. */
import {
  Alert, Box, Button, Chip, Link, MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { istToday } from "../../app/businessDate";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import {
  closureRule, identifierKindsFor, isRedemption, isZeroOrNegativeAmount, parseOptionalAmount, POSITIVE_AMOUNT_MESSAGE, portfolioChangesApi, type IdentifierKind, type PortfolioAccess, type PortfolioTask,
} from "./changesApi";
import { changesKeys } from "./changesQueries";
import { formatAmount, formatMoney } from "./holdingsApi";
import { MandatePanel } from "./MandatePanel";
import { AccessGate, TaskBadges } from "./opsShared";

const NO_CLOSURE = "none";
const KIND_LABEL: Record<IdentifierKind, string> = { FOLIO: "Folio", ACCOUNT: "Account", POLICY: "Policy", LOAN: "Loan" };

function Queue() {
  const [status, setStatus] = useState("");
  const tasks = useQuery({ queryKey: changesKeys.tasks(status), queryFn: () => portfolioChangesApi.tasks(status || undefined) });
  const rows = tasks.data?.results ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Portfolio Changes</Typography>
      <Typography variant="body2" color="text.secondary">One task per accepted product-change section. Executing a task updates the client's holdings.</Typography>
      <TextField select size="small" label="Status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ maxWidth: 220 }}>
        <MenuItem value="">All</MenuItem><MenuItem value="PENDING">Pending</MenuItem><MenuItem value="EXECUTED">Executed</MenuItem><MenuItem value="CANCELLED">Cancelled</MenuItem>
      </TextField>
      <ApiErrorAlert error={tasks.error} />
      {tasks.isPending && <Typography>Loading…</Typography>}
      {tasks.data && rows.length === 0 && <Alert severity="info">No portfolio change tasks.</Alert>}
      {rows.length > 0 && (
        <Table size="small" aria-label="Portfolio change tasks">
          <TableHead><TableRow>
            <TableCell>Client</TableCell><TableCell>Area</TableCell><TableCell>Product</TableCell><TableCell align="right">Amount</TableCell><TableCell>Status</TableCell><TableCell />
          </TableRow></TableHead>
          <TableBody>{rows.map((t) => (
            <TableRow key={t.id}>
              <TableCell>{t.client.name} <Typography component="span" variant="caption">{t.client.client_code}</Typography></TableCell>
              <TableCell>{t.area_label}{t.action_label && <Chip size="small" variant="outlined" sx={{ ml: 1 }} label={t.action_label} />}</TableCell>
              <TableCell>{t.action === "SIP_STOP" && t.stop_target ? t.stop_target.product_name : t.product_display}</TableCell>
              <TableCell align="right">{formatAmount(t.amount)}</TableCell>
              <TableCell><TaskBadges status={t.status} reviewStatus={t.review?.status ?? null} escalationOpen={t.escalation?.status === "OPEN"} /></TableCell>
              <TableCell><Link component={RouterLink} to={`/portfolio-changes/${t.id}`}>Open</Link></TableCell>
            </TableRow>
          ))}</TableBody>
        </Table>
      )}
    </Stack>
  );
}

export function PortfolioChangesQueuePage() {
  return <AccessGate flag={(a) => a.can_execute || a.can_independent_review}>{() => <Queue />}</AccessGate>;
}

function ExecutionForm({ task, access }: { task: PortfolioTask; access: PortfolioAccess }) {
  const qc = useQueryClient();
  const area = access.areas.find((a) => a.code === task.area);
  const rule = closureRule(area);
  const action = task.action ?? "";
  const redeem = isRedemption(action);
  const plain = action === ""; // change / switch: the identifier, closure and amount rules of the area apply
  const hasClosure = plain && !!task.existing && rule !== "none"; // never for SIP: no replacement concept
  const needsClosure = hasClosure && rule === "required";
  const kinds = identifierKindsFor(task.area);
  const [date, setDate] = useState(istToday());
  const [closure, setClosure] = useState(rule === "optional" ? NO_CLOSURE : "");
  const [amount, setAmount] = useState("");
  const [kind, setKind] = useState<IdentifierKind>(kinds[0]);
  const [value, setValue] = useState("");
  const [evidence, setEvidence] = useState("");
  const [remarks, setRemarks] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.execute(task.id, {
      version: task.version, execution_date: date, closure: hasClosure && closure !== NO_CLOSURE ? (closure as "FULL" | "PARTIAL") : "",
      executed_amount: action === "SIP_STOP" ? null : parseOptionalAmount(amount) ?? null,
      identifier_kind: plain ? kind : "", identifier_value: plain ? value.trim() : "",
      evidence_reference: evidence.trim(), remarks: remarks.trim(),
    }),
    onSuccess: (data) => { qc.setQueryData(changesKeys.task(task.id), data); return qc.invalidateQueries({ queryKey: ["portfolio-changes"] }); },
  });
  function submit() {
    const e: Record<string, string> = {};
    if (!date) e.date = "Execution date is required.";
    if (needsClosure && !closure) e.closure = "Choose Full or Partial.";
    if (action !== "SIP_STOP") {
      const parsed = parseOptionalAmount(amount);
      if (isZeroOrNegativeAmount(amount)) e.amount = POSITIVE_AMOUNT_MESSAGE;
      else if (parsed === undefined) e.amount = "Enter a number such as 25000 or 25000.50, or leave it empty.";
      else if (action === "PARTIAL_REDEMPTION" && parsed === null) e.amount = "The executed redemption amount is required for a partial redemption.";
    }
    if (plain && !value.trim()) e.value = "Identifier is required.";
    if (!evidence.trim()) e.evidence = "Evidence reference is required.";
    setErrors(e);
    if (Object.keys(e).length === 0) run.mutate();
  }
  return (
    <Box component="form" aria-label="Execute this change" onSubmit={(ev) => { ev.preventDefault(); submit(); }}>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Execute this change</Typography>
      <Stack spacing={2} sx={{ maxWidth: 560 }}>
        <TextField type="date" label="Execution date" value={date} onChange={(e) => setDate(e.target.value)} error={!!errors.date} helperText={errors.date}
          slotProps={{ inputLabel: { shrink: true } }} />
        {hasClosure && (
          <TextField select label="Closure" value={closure} onChange={(e) => setClosure(e.target.value)} error={!!errors.closure}
            helperText={errors.closure ?? (needsClosure ? "Does this change close the existing product fully or partly?"
              : "Optional. Leave None if the existing product is untouched.")}>
            {!needsClosure && <MenuItem value={NO_CLOSURE}>None</MenuItem>}
            <MenuItem value="FULL">Full</MenuItem><MenuItem value="PARTIAL">Partial</MenuItem>
          </TextField>
        )}
        {action !== "SIP_STOP" && <TextField label={redeem ? "Executed redemption amount" : "Executed amount"} value={amount} onChange={(e) => setAmount(e.target.value)} error={!!errors.amount}
          helperText={errors.amount ?? (action === "PARTIAL_REDEMPTION" ? "Required. The amount actually redeemed."
            : "Optional. Leave empty if unavailable (it is never treated as zero).")} />}
        {action === "SIP_STOP" && <Typography variant="body2" color="text.secondary">Recording this stops the SIP; it does not reduce the accumulated investment.</Typography>}
        {plain && <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
          <TextField select label="Identifier kind" value={kind} onChange={(e) => setKind(e.target.value as IdentifierKind)} sx={{ minWidth: 160 }}>
            {kinds.map((k) => <MenuItem key={k} value={k}>{KIND_LABEL[k]}</MenuItem>)}
          </TextField>
          <TextField label="Identifier" value={value} onChange={(e) => setValue(e.target.value)} error={!!errors.value}
            helperText={errors.value ?? "Folio, account, policy or loan number of the new product."} sx={{ flex: 1 }} />
        </Stack>}
        <TextField label="Evidence reference" value={evidence} onChange={(e) => setEvidence(e.target.value)} error={!!errors.evidence} helperText={errors.evidence} />
        <TextField label="Remarks" value={remarks} onChange={(e) => setRemarks(e.target.value)} multiline minRows={2} helperText="Optional." />
        <ApiErrorAlert error={run.error} />
        <Button type="submit" variant="contained" disabled={run.isPending} sx={{ alignSelf: "flex-start" }}>Record execution</Button>
      </Stack>
    </Box>
  );
}

function CancellationRequestForm({ task }: { task: PortfolioTask }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const [missing, setMissing] = useState(false);
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.requestCancellation(task.id, reason.trim()),
    onSuccess: (data) => { qc.setQueryData(changesKeys.task(task.id), data); return qc.invalidateQueries({ queryKey: ["portfolio-changes"] }); },
  });
  return (
    <Box component="form" aria-label="Request cancellation" onSubmit={(ev) => { ev.preventDefault(); if (!reason.trim()) setMissing(true); else run.mutate(); }}>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Request cancellation</Typography>
      <Stack spacing={2} sx={{ maxWidth: 560 }}>
        <Typography variant="body2" color="text.secondary">An uninvolved Admin approves or rejects the request. The task is kept with its history and cannot be executed while a request is pending.</Typography>
        <TextField label="Reason for cancellation" value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2}
          error={missing && !reason.trim()} helperText={missing && !reason.trim() ? "A reason is required." : undefined} />
        <ApiErrorAlert error={run.error} />
        <Button type="submit" variant="outlined" color="warning" disabled={run.isPending} sx={{ alignSelf: "flex-start" }}>Submit cancellation request</Button>
      </Stack>
    </Box>
  );
}

function CancellationSection({ t }: { t: PortfolioTask }) {
  const c = t.cancellation;
  if (!c) return null;
  const label = c.status === "PENDING" ? "Pending an Admin's decision" : c.status === "APPROVED" ? "Approved" : "Rejected";
  return (
    <Box component="section" aria-label="Cancellation request">
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Cancellation request</Typography>
      <Table size="small"><TableBody>
        <TableRow><TableCell component="th" scope="row">Status</TableCell><TableCell>{label}</TableCell></TableRow>
        <TableRow><TableCell component="th" scope="row">Reason</TableCell><TableCell>{c.reason}</TableCell></TableRow>
        <TableRow><TableCell component="th" scope="row">Requested by</TableCell><TableCell>{c.requested_by_name} on {c.requested_at.slice(0, 10)}</TableCell></TableRow>
        {c.decided_by_name && <TableRow><TableCell component="th" scope="row">Decided by</TableCell>
          <TableCell>{c.decided_by_name}{c.decided_at && ` on ${c.decided_at.slice(0, 10)}`}</TableCell></TableRow>}
        {c.decision_note && <TableRow><TableCell component="th" scope="row">Decision note</TableCell><TableCell>{c.decision_note}</TableCell></TableRow>}
      </TableBody></Table>
    </Box>
  );
}

function Detail({ id, access }: { id: number; access: PortfolioAccess }) {
  const query = useQuery({ queryKey: changesKeys.task(id), queryFn: () => portfolioChangesApi.task(id) });
  if (query.isError) return <ApiErrorAlert error={query.error} />;
  const t = query.data;
  if (!t) return <Typography>Loading…</Typography>;
  const ex = t.execution;
  return (
    <Stack spacing={2}>
      <Link component={RouterLink} to="/portfolio-changes">Back to Portfolio Changes</Link>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="h2" component="h1">{t.area_label} — {t.client.name}</Typography>
        {t.action_label && <Chip size="small" color="primary" variant="outlined" label={t.action_label} />}
        <TaskBadges status={t.status} reviewStatus={t.review?.status ?? null} escalationOpen={t.escalation?.status === "OPEN"} />
      </Stack>
      {t.retry_of && <Typography variant="body2">Retry of <Link component={RouterLink} to={`/portfolio-changes/${t.retry_of.id}`}>task #{t.retry_of.id}</Link></Typography>}
      {(t.retried_by ?? []).map((r) => (
        <Typography key={r.id} variant="body2">Retried by <Link component={RouterLink} to={`/portfolio-changes/${r.id}`}>task #{r.id}</Link> ({r.status.toLowerCase()})</Typography>
      ))}
      {t.escalation?.reason_code === "NO_ELIGIBLE_EXECUTOR" && t.escalation.status === "OPEN" && (
        <Alert severity="info">No eligible Operations employee was available to execute this task, so the Admin has been notified. It stays pending until an eligible employee executes it.</Alert>
      )}
      <Table size="small" aria-label="Task details"><TableBody>
        {t.action_label && <TableRow><TableCell component="th" scope="row">Action</TableCell><TableCell>{t.action_label}</TableCell></TableRow>}
        {t.stop_target && <TableRow><TableCell component="th" scope="row">SIP to stop</TableCell>
          <TableCell>{t.stop_target.product_name} — {t.stop_target.amount === null ? "Amount unavailable" : `${formatMoney(t.stop_target.amount)}/month`}</TableCell></TableRow>}
        {t.action !== "SIP_STOP" && <TableRow><TableCell component="th" scope="row">Existing Product</TableCell>
          <TableCell>{t.existing ? `${t.existing.product_name} — ${t.existing.identifier_label} — ${formatAmount(t.existing.amount)}` : "No Existing Product"}</TableCell></TableRow>}
        {!t.action && <TableRow><TableCell component="th" scope="row">Recommended / New Product</TableCell><TableCell>{t.product_display}</TableCell></TableRow>}
        <TableRow><TableCell component="th" scope="row">Product Category</TableCell><TableCell>{t.category.name}</TableCell></TableRow>
        {t.action !== "SIP_STOP" && <TableRow><TableCell component="th" scope="row">Amount</TableCell><TableCell>{formatAmount(t.amount)}</TableCell></TableRow>}
        <TableRow><TableCell component="th" scope="row">Reason for Change</TableCell><TableCell>{t.reason}</TableCell></TableRow>
        <TableRow><TableCell component="th" scope="row">Reference / Evidence</TableCell><TableCell>{t.evidence_reference}</TableCell></TableRow>
      </TableBody></Table>

      {t.status === "PENDING" && t.can_execute && <ExecutionForm task={t} access={access} />}
      {t.status === "PENDING" && !t.can_execute && (t.cancellation?.status === "PENDING"
        ? <Alert severity="warning">A cancellation request is pending, so this task cannot be executed until an Admin decides it.</Alert>
        : <Alert severity="info">You cannot execute this task.</Alert>)}
      {t.status === "CANCELLED" && <Alert severity="info">This task was cancelled. It is kept for the record and cannot be executed.</Alert>}

      <CancellationSection t={t} />
      {t.can_request_cancellation && <CancellationRequestForm task={t} />}

      {ex && (
        <Box component="section" aria-label="Execution result">
          <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Execution result</Typography>
          <Table size="small"><TableBody>
            <TableRow><TableCell component="th" scope="row">Executed by</TableCell><TableCell>{ex.executed_by_name} on {ex.execution_date}</TableCell></TableRow>
            {ex.closure && <TableRow><TableCell component="th" scope="row">Closure</TableCell><TableCell>{ex.closure === "FULL" ? "Full" : "Partial"}</TableCell></TableRow>}
            {t.action !== "SIP_STOP" && <TableRow><TableCell component="th" scope="row">Executed amount</TableCell><TableCell>{formatAmount(ex.executed_amount)}</TableCell></TableRow>}
            {ex.identifier_value && <TableRow><TableCell component="th" scope="row">New product identifier</TableCell><TableCell>{ex.identifier_kind} {ex.identifier_value}</TableCell></TableRow>}
            <TableRow><TableCell component="th" scope="row">Evidence reference</TableCell><TableCell>{ex.evidence_reference}</TableCell></TableRow>
            {ex.remarks && <TableRow><TableCell component="th" scope="row">Remarks</TableCell><TableCell>{ex.remarks}</TableCell></TableRow>}
          </TableBody></Table>
          {t.review && (
            <Typography variant="body2" sx={{ mt: 1 }}>
              Independent review: {t.review.status === "PENDING" ? "pending" : `${t.review.status === "SATISFACTORY" ? "satisfactory" : "exception raised"} (${t.review.reviewer_name ?? ""})`}
              {t.review.remarks && ` — ${t.review.remarks}`}
            </Typography>
          )}
        </Box>
      )}

      <MandatePanel task={t} canCreate={access.can_execute} />

      <Box component="section" aria-label="Event history">
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Event history</Typography>
        {t.events.length === 0 ? <Typography variant="body2" color="text.secondary">No events yet.</Typography> : (
          <Table size="small" aria-label="Events">
            <TableHead><TableRow><TableCell>When</TableCell><TableCell>Action</TableCell><TableCell>By</TableCell></TableRow></TableHead>
            <TableBody>{t.events.map((e, i) => (
              <TableRow key={i}><TableCell>{e.created_at.slice(0, 16).replace("T", " ")}</TableCell><TableCell>{e.action}</TableCell><TableCell>{e.actor_name}</TableCell></TableRow>
            ))}</TableBody>
          </Table>
        )}
      </Box>
    </Stack>
  );
}

export function PortfolioTaskDetailPage() {
  const id = Number(useParams().id);
  return <AccessGate flag={(a) => a.can_execute || a.can_independent_review}>{(a) => <Detail id={id} access={a} />}</AccessGate>;
}
