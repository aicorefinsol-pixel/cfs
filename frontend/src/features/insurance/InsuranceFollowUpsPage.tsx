/** Insurance Follow-ups (4 Nov 2026, correction 2): one list over the three EXISTING sources,
 * read from GET /insurance/follow-ups/overview/:
 * - Prospect: scheduled prospect follow-ups (can be completed or cancelled here, through the
 *   existing follow-up endpoints) and the next follow-up noted on a prospect contact;
 * - Client call: the next follow-up date of an Insurance Client call log entry (information
 *   only: no task, reminder or notification is created from it);
 * - Renewal: renewal follow-ups with client, policy, renewal due date and case status.
 * Every row links to its original record, where it is changed. Nothing is copied or stored here. */
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Stack,
  TextField, Typography,
} from "@mui/material";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { api } from "../../api/apiClient";
import { insuranceApi } from "../../api/endpoints";
import type { InsuranceContactMode, InsuranceContactOutcome, Paginated } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { formatDate } from "./clientPolicyLabels";
import { ConfirmDialog, SuccessNote } from "./ClientPolicyShared";

// --- API -----------------------------------------------------------------------------------

export type FollowUpSource = "PROSPECT" | "CLIENT_CALL" | "RENEWAL" | "CFS_LEAD";
export type FollowUpState = "OPEN" | "DONE" | "CANCELLED";

export interface FollowUpRow {
  id: string;
  source: FollowUpSource;
  source_label: string;
  record_type: "PROSPECT_FOLLOW_UP" | "PROSPECT_CONTACT" | "CLIENT_CALL" | "RENEWAL_FOLLOW_UP" | "LEAD_FOLLOW_UP";
  record_label: string;
  record_id: number;
  due_on: string;
  due_at: string | null;
  state: FollowUpState;
  state_label: string;
  state_detail: string | null;
  timing: "OVERDUE" | "TODAY" | "UPCOMING" | null;
  timing_label: string | null;
  actionable: boolean;
  name: string;
  reference: string | null;
  link: { kind: "prospect" | "client" | "renewal_case" | "lead"; id: number };
  contact_person: string | null;
  context_at: string | null;
  outcome_label: string | null;
  notes: string;
  assigned_to_name: string | null;
  policy_number: string | null;
  insurer: string | null;
  renewal_due_date: string | null;
  case_status_label: string | null;
}

export interface FollowUpFilters {
  source: "all" | "prospect" | "client_call" | "renewal" | "lead";
  status: "open" | "overdue" | "today" | "upcoming" | "done" | "cancelled" | "all";
  date_from: string;
  date_to: string;
}

const PAGE_SIZE = 50;

export const followUpOverviewApi = {
  list: (f: FollowUpFilters, page: number) =>
    api<Paginated<FollowUpRow>>("/insurance/follow-ups/overview/", {
      query: {
        source: f.source, status: f.status, date_from: f.date_from || undefined, date_to: f.date_to || undefined,
        page, page_size: PAGE_SIZE,
      },
    }),
};

const SOURCES: { value: FollowUpFilters["source"]; label: string }[] = [
  { value: "all", label: "All sources" },
  { value: "prospect", label: "Prospect" },
  { value: "client_call", label: "Client call" },
  { value: "renewal", label: "Renewal" },
  { value: "lead", label: "CFS Lead" },
];

const STATUSES: { value: FollowUpFilters["status"]; label: string }[] = [
  { value: "open", label: "Open (overdue, today, upcoming)" },
  { value: "overdue", label: "Overdue" },
  { value: "today", label: "Due today" },
  { value: "upcoming", label: "Upcoming" },
  { value: "done", label: "Done" },
  { value: "cancelled", label: "Cancelled" },
  { value: "all", label: "All" },
];

const SOURCE_COLOR: Record<FollowUpSource, "primary" | "secondary" | "info" | "warning"> = {
  PROSPECT: "primary", CLIENT_CALL: "secondary", RENEWAL: "info", CFS_LEAD: "warning",
};

export function linkTo(row: FollowUpRow): string {
  if (row.link.kind === "prospect") return `/insurance/prospects/${row.link.id}`;
  if (row.link.kind === "client") return `/insurance/clients/${row.link.id}`;
  if (row.link.kind === "lead") return `/business-leads/${row.link.id}`; // the lead workspace owns this follow-up
  return `/insurance/renewals/cases/${row.link.id}`;
}

const LINK_TEXT: Record<FollowUpRow["link"]["kind"], string> = {
  prospect: "Open prospect", client: "Open client call history", renewal_case: "Open renewal case", lead: "Open CFS Lead (update the follow-up there)",
};

// --- complete dialog (existing prospect follow-up endpoint) ----------------------------------

const MODES: { value: InsuranceContactMode; label: string }[] = [
  { value: "CALL", label: "Call" }, { value: "MEETING", label: "Meeting" }, { value: "EMAIL", label: "Email" },
  { value: "WHATSAPP", label: "WhatsApp" }, { value: "OTHER", label: "Other" },
];
const OUTCOMES: { value: InsuranceContactOutcome; label: string }[] = [
  { value: "CONNECTED", label: "Connected" }, { value: "NO_ANSWER", label: "No answer" },
  { value: "INTERESTED", label: "Interested" }, { value: "CALLBACK_REQUIRED", label: "Callback required" },
  { value: "NOT_INTERESTED", label: "Not interested" }, { value: "OTHER", label: "Other" },
];

function localDateTimeValue(date = new Date()) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function CompleteDialog({ row, onClose, onDone }: { row: FollowUpRow; onClose: () => void; onDone: () => void }) {
  const [contactedAt, setContactedAt] = useState(() => localDateTimeValue());
  const [mode, setMode] = useState<InsuranceContactMode>("CALL");
  const [outcome, setOutcome] = useState<InsuranceContactOutcome>("CONNECTED");
  const [notes, setNotes] = useState("");
  const [next, setNext] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const complete = useMutation({
    mutationFn: () => insuranceApi.completeFollowUp(row.record_id, {
      contacted_at: new Date(contactedAt).toISOString(), mode, outcome, notes: notes.trim(),
      next_followup_at: next ? new Date(next).toISOString() : null,
    }),
    onSuccess: onDone,
  });
  const submit = () => {
    if (!contactedAt || !notes.trim()) { setProblem("Enter the contact date and time and the notes."); return; }
    setProblem(null);
    complete.mutate();
  };
  return (
    <Dialog open onClose={complete.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="complete-title">
      <DialogTitle id="complete-title">Complete follow-up — {row.name}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField label="Contacted at" type="datetime-local" value={contactedAt} required
            onChange={(e) => setContactedAt(e.target.value)} InputLabelProps={{ shrink: true }} />
          <TextField select label="Contact mode" value={mode} onChange={(e) => setMode(e.target.value as InsuranceContactMode)}>
            {MODES.map((m) => <MenuItem key={m.value} value={m.value}>{m.label}</MenuItem>)}
          </TextField>
          <TextField select label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as InsuranceContactOutcome)}>
            {OUTCOMES.map((o) => <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>)}
          </TextField>
          <TextField label="Contact notes" value={notes} required multiline minRows={3} inputProps={{ maxLength: 4000 }}
            onChange={(e) => setNotes(e.target.value)} />
          <TextField label="Next follow-up (optional)" type="datetime-local" value={next} InputLabelProps={{ shrink: true }}
            helperText="Only if another follow-up is needed." onChange={(e) => setNext(e.target.value)} />
          {problem && <Alert severity="error" role="alert">{problem}</Alert>}
          <ApiErrorAlert error={complete.error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={complete.isPending}>Close</Button>
        <Button variant="contained" onClick={submit} disabled={complete.isPending}>Save completion</Button>
      </DialogActions>
    </Dialog>
  );
}

// --- page ----------------------------------------------------------------------------------

function DueCell({ row }: { row: FollowUpRow }) {
  return (
    <Stack spacing={0.5} alignItems="flex-start">
      <span>{row.due_at ? <DateTimeText value={row.due_at} /> : formatDate(row.due_on)}</span>
      {row.timing && (
        <Chip size="small" label={row.timing_label}
          color={row.timing === "OVERDUE" ? "error" : row.timing === "TODAY" ? "warning" : "default"} />
      )}
    </Stack>
  );
}

function DetailsCell({ row }: { row: FollowUpRow }) {
  const lines: string[] = [];
  if (row.source === "RENEWAL") {
    lines.push(`Policy ${row.policy_number ?? "—"} · ${row.insurer ?? "—"}`);
    lines.push(`Renewal due ${formatDate(row.renewal_due_date)} · Case: ${row.case_status_label ?? "—"}`);
  }
  if (row.contact_person) lines.push(`Contact person: ${row.contact_person}`);
  if (row.outcome_label) lines.push(`Outcome: ${row.outcome_label}`);
  return (
    <Stack spacing={0.25} sx={{ maxWidth: 380 }}>
      <Typography variant="caption" color="text.secondary">{row.record_label}</Typography>
      {row.context_at && (
        <Typography variant="body2">{row.source === "CLIENT_CALL" ? "Call" : "Contact"} on <DateTimeText value={row.context_at} /></Typography>
      )}
      {lines.map((line) => <Typography key={line} variant="body2">{line}</Typography>)}
      {row.notes && <Typography variant="body2" color="text.secondary" sx={{ whiteSpace: "pre-wrap" }}>{row.notes}</Typography>}
    </Stack>
  );
}

export function InsuranceFollowUpsPage() {
  const [filters, setFilters] = useState<FollowUpFilters>({ source: "all", status: "open", date_from: "", date_to: "" });
  const [page, setPage] = useState(0);
  const [completing, setCompleting] = useState<FollowUpRow | null>(null);
  const [cancelling, setCancelling] = useState<FollowUpRow | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ["insurance", "follow-up-overview", filters, page],
    queryFn: () => followUpOverviewApi.list(filters, page + 1),
    placeholderData: keepPreviousData,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["insurance", "follow-up-overview"] });
  const cancel = useMutation({
    mutationFn: (row: FollowUpRow) => insuranceApi.cancelFollowUp(row.record_id),
    onSuccess: () => { setCancelling(null); setDone("Follow-up cancelled."); void refresh(); },
  });
  const set = (key: keyof FollowUpFilters) => (e: { target: { value: string } }) => {
    setFilters({ ...filters, [key]: e.target.value }); setPage(0);
  };

  const columns: Column<FollowUpRow>[] = [
    { key: "source", header: "Source", render: (r) => <Chip size="small" color={SOURCE_COLOR[r.source]} label={r.source_label} /> },
    { key: "due", header: "Follow-up date", render: (r) => <DueCell row={r} /> },
    { key: "name", header: "Prospect / client", render: (r) => (
      <Stack spacing={0.25}>
        <Link component={RouterLink} to={linkTo(r)} aria-label={`${LINK_TEXT[r.link.kind]}: ${r.name}`}><strong>{r.name}</strong></Link>
        {r.reference && <Typography variant="caption" color="text.secondary">{r.reference}</Typography>}
      </Stack>
    ) },
    { key: "details", header: "Details", render: (r) => <DetailsCell row={r} /> },
    { key: "owner", header: "Responsible / called by", render: (r) => r.assigned_to_name ?? "—" },
    { key: "status", header: "Status", render: (r) => (
      <Stack spacing={0.25} alignItems="flex-start">
        <Chip size="small" label={r.state_label} color={r.state === "DONE" ? "success" : r.state === "CANCELLED" ? "default" : "primary"} />
        {r.state_detail && <Typography variant="caption" color="text.secondary">{r.state_detail}</Typography>}
      </Stack>
    ) },
    { key: "actions", header: "", render: (r) => r.actionable ? (
      <Stack direction="row" spacing={1}>
        <Button size="small" variant="contained" onClick={() => { setDone(null); setCompleting(r); }}
          aria-label={`Complete follow-up of ${r.name}`}>Complete</Button>
        <Button size="small" color="error" onClick={() => { setDone(null); cancel.reset(); setCancelling(r); }}
          aria-label={`Cancel follow-up of ${r.name}`}>Cancel</Button>
      </Stack>
    ) : <Link component={RouterLink} to={linkTo(r)}>{LINK_TEXT[r.link.kind]}</Link> },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Insurance" title="Insurance Follow-ups"
        subtitle="Prospect, client call and renewal follow-ups in one list. Each entry opens its original record." />
      <Box component="form" aria-label="Follow-up filters" sx={{ display: "flex", flexWrap: "wrap", gap: 2 }}
        onSubmit={(e) => e.preventDefault()}>
        <TextField select size="small" label="Source" value={filters.source} onChange={set("source")} sx={{ minWidth: 180 }}>
          {SOURCES.map((s) => <MenuItem key={s.value} value={s.value}>{s.label}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Status" value={filters.status} onChange={set("status")} sx={{ minWidth: 260 }}>
          {STATUSES.map((s) => <MenuItem key={s.value} value={s.value}>{s.label}</MenuItem>)}
        </TextField>
        <TextField size="small" type="date" label="From date" value={filters.date_from} onChange={set("date_from")} InputLabelProps={{ shrink: true }} />
        <TextField size="small" type="date" label="To date" value={filters.date_to} onChange={set("date_to")} InputLabelProps={{ shrink: true }} />
      </Box>
      <Typography variant="body2" color="text.secondary">
        Client call follow-up dates are for information only: no task or reminder is created from them.
      </Typography>
      <SuccessNote message={done} onClose={() => setDone(null)} />
      {list.isError && <ApiErrorAlert error={list.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption="Insurance follow-ups" columns={columns} rows={list.data?.results ?? []} getRowId={(r) => r.id}
          loading={list.isFetching} total={list.data?.count ?? 0} page={page} pageSize={PAGE_SIZE} onPageChange={setPage}
          emptyMessage="No follow-ups match these filters." />
      </Box>
      {completing && (
        <CompleteDialog row={completing} onClose={() => setCompleting(null)}
          onDone={() => { setCompleting(null); setDone("Follow-up completed."); void refresh(); }} />
      )}
      {cancelling && (
        <ConfirmDialog title="Cancel follow-up" confirmLabel="Cancel follow-up" danger pending={cancel.isPending}
          error={cancel.error} onConfirm={() => cancel.mutate(cancelling)} onClose={() => setCancelling(null)}>
          Cancel the follow-up of {cancelling.name} on {cancelling.due_at ? <DateTimeText value={cancelling.due_at} /> : formatDate(cancelling.due_on)}? It stays in the history as cancelled.
        </ConfirmDialog>
      )}
    </Stack>
  );
}
