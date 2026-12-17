/** Pieces shared by the Insurance client, insurer, policy and renewal screens. */
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText,
  DialogTitle, List, ListItem, ListItemText, Paper, Typography,
} from "@mui/material";
import { useEffect, useState, type ReactNode } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText, formatIST } from "../../components/DateTimeText";
import type { InsuranceHistoryRow, PolicyStatus, RenewalStatus } from "./clientPolicyApi";
import {
  CALL_OUTCOME_LABEL, CALL_TYPE_LABEL, FIELD_LABEL, POLICY_STATUS_LABEL, RENEWAL_STATUS_LABEL, formatAmount, formatDate,
} from "./clientPolicyLabels";

export function PolicyStatusChip({ status }: { status: PolicyStatus }) {
  const color = status === "ACTIVE" ? "success" : status === "LAPSED" ? "warning" : "default";
  return <Chip size="small" color={color} label={POLICY_STATUS_LABEL[status]} />;
}

/** Renewal outcome chip: "Renewed" is shown where a renewal term is listed (Renewed view). */
export function RenewalChip({ status, renewed }: { status?: RenewalStatus; renewed?: boolean }) {
  if (renewed) return <Chip size="small" color="success" label="Renewed" />;
  if (!status || status === "NOT_APPLICABLE" || status === "NOT_DUE") return <span>—</span>;
  const closed = status === "DECLINED" || status === "LOST";
  const color = closed ? "error" : status === "RENEWED" ? "success" : status === "UPCOMING" ? "default" : "warning";
  return <Chip size="small" variant={closed || status === "RENEWED" ? "filled" : "outlined"} color={color} label={RENEWAL_STATUS_LABEL[status]} />;
}

export function ActiveChip({ active }: { active: boolean }) {
  return <Chip size="small" variant={active ? "filled" : "outlined"} color={active ? "success" : "default"} label={active ? "Active" : "Inactive"} />;
}

/** Waits until typing pauses, so a search box does not send one request per keystroke. */
export function useDebounced<T>(value: T, delayMs = 300): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return settled;
}

export function PageLoading({ label }: { label: string }) {
  return (
    <Box sx={{ display: "grid", placeItems: "center", minHeight: "30vh" }}>
      <CircularProgress aria-label={label} />
    </Box>
  );
}

/** A confirmation step for consequential actions (lifecycle changes, deactivation, unlinking).
 * The action runs only from the confirm button; the dialog stays open on an error. */
export function ConfirmDialog({ title, children, confirmLabel, danger, pending, error, onConfirm, onClose }: {
  title: string; children: ReactNode; confirmLabel: string; danger?: boolean; pending?: boolean;
  error?: unknown; onConfirm: () => void; onClose: () => void;
}) {
  return (
    <Dialog open onClose={pending ? undefined : onClose} fullWidth maxWidth="xs" aria-labelledby="confirm-title">
      <DialogTitle id="confirm-title">{title}</DialogTitle>
      <DialogContent>
        <DialogContentText component="div">{children}</DialogContentText>
        {error ? <Box sx={{ mt: 2 }}><ApiErrorAlert error={error} /></Box> : null}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={pending}>Go back</Button>
        <Button variant="contained" color={danger ? "error" : "primary"} onClick={onConfirm} disabled={pending}>
          {confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** "Saved." style confirmation shown after an action completes. */
export function SuccessNote({ message, onClose }: { message: string | null; onClose: () => void }) {
  if (!message) return null;
  return <Alert severity="success" role="status" onClose={onClose}>{message}</Alert>;
}

type Pair = { old?: unknown; new?: unknown };

const MONEY_FIELDS = new Set(["premium_amount", "sum_insured"]);
const DATE_FIELDS = new Set(["start_date", "expiry_date", "renewed_on", "received_on", "next_follow_up_on"]);

function show(field: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") {
    const ref = value as { serial?: string; name?: string; full_name?: string };
    if (ref.serial) return `${ref.serial} · ${ref.name ?? ""}`.trim();
    return ref.full_name ?? ref.name ?? JSON.stringify(value);
  }
  const text = String(value);
  if (MONEY_FIELDS.has(field)) return formatAmount(text);
  if (DATE_FIELDS.has(field)) return formatDate(text);
  if (field === "status") return POLICY_STATUS_LABEL[text as PolicyStatus] ?? text;
  if (field === "renewal_outcome") return text === "DECLINED" ? "Declined" : text === "PENDING" ? "Pending" : text;
  if (field === "call_type") return CALL_TYPE_LABEL[text] ?? text;
  if (field === "outcome") return CALL_OUTCOME_LABEL[text] ?? text;
  if (field === "called_at") return formatIST(text);
  return text;
}

/** One line per change, from the server's append-only event: field: old → new. */
export function describeChanges(changes: Record<string, unknown>): string[] {
  const lines: string[] = [];
  const fields = changes.fields as Record<string, Pair> | undefined;
  if (fields && typeof fields === "object") {
    for (const [field, pair] of Object.entries(fields)) {
      lines.push(`${FIELD_LABEL[field] ?? field}: ${show(field, pair?.old)} → ${show(field, pair?.new)}`);
    }
  }
  const before = changes.old as Record<string, unknown> | undefined;
  const after = changes.new as Record<string, unknown> | undefined;
  if (before && after && typeof before === "object" && typeof after === "object") {
    for (const field of ["policy_number", "premium_amount", "premium_frequency", "sum_insured", "start_date", "expiry_date"]) {
      if (before[field] !== after[field]) {
        lines.push(`${FIELD_LABEL[field] ?? field}: ${show(field, before[field])} → ${show(field, after[field])}`);
      }
    }
    if (after.sequence) lines.push(`New term #${String(after.sequence)}`);
  }
  const values = changes.values as Record<string, unknown> | undefined;
  if (changes.receipt_id && values && typeof values === "object" && values.referring_rm) {
    lines.push(`Business RM: ${show("referring_rm", values.referring_rm)}, received ${show("received_on", values.received_on)}`);
    if (values.source_transaction) lines.push(`From the RM's business record #${String(values.source_transaction)}`);
    if (values.insurance_type) lines.push(`Insurance type: ${String(values.insurance_type)}${values.insurance_type_details ? `: ${String(values.insurance_type_details)}` : ""}`);
  }
  if (changes.link_id) lines.push(`CRM business record #${String(changes.crm_transaction_id)}`);
  if (typeof changes.reason === "string" && changes.reason) lines.push(`Reason: ${changes.reason}`);
  const confirmed = changes.duplicate_confirmed;
  if (Array.isArray(confirmed) && confirmed.length) {
    lines.push(`Saved after confirming a possible duplicate of client #${confirmed.join(", #")}`);
  }
  return lines;
}

export function HistoryList({ label, rows, eventLabels, loading, error }: {
  label: string; rows: InsuranceHistoryRow[] | undefined; eventLabels: Record<string, string>;
  loading: boolean; error: unknown;
}) {
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>History</Typography>
      {loading && <CircularProgress size={20} aria-label="Loading history" />}
      {error ? <ApiErrorAlert error={error} /> : null}
      {!loading && !error && (rows ?? []).length === 0 && (
        <Typography color="text.secondary">No history yet.</Typography>
      )}
      {(rows ?? []).length > 0 && (
        <List dense aria-label={label}>
          {[...(rows ?? [])].reverse().map((row) => {
            const lines = describeChanges(row.changes);
            return (
              <ListItem key={row.id} divider alignItems="flex-start">
                <ListItemText
                  primary={<><strong>{eventLabels[row.event_type] ?? row.event_type}</strong>{" · "}{row.actor_name ?? "System"}{" · "}<DateTimeText value={row.created_at} /></>}
                  secondary={lines.length ? lines.map((line) => <span key={line} style={{ display: "block" }}>{line}</span>) : null}
                  slotProps={{ secondary: { component: "div" } }}
                />
              </ListItem>
            );
          })}
        </List>
      )}
    </Paper>
  );
}

/** Label / value rows on a detail page. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <Box component="dl" sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", sm: "180px 1fr" }, columnGap: 2, rowGap: 1, m: 0 }}>
      {rows.map(([label, value]) => (
        <Box key={label} sx={{ display: "contents" }}>
          <Typography component="dt" color="text.secondary">{label}</Typography>
          <Typography component="dd" sx={{ m: 0, overflowWrap: "anywhere" }}>{value}</Typography>
        </Box>
      ))}
    </Box>
  );
}
