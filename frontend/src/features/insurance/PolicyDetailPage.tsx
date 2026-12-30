/** One policy: current term, every earlier term, actions and append-only history.
 * Lifecycle rules (Q1, D-B) are enforced by the server; the buttons only reflect them:
 * - Lapse: active and already expired (before today, IST).
 * - Cancel: active and not yet expired.
 * - Reinstate: lapsed only. Cancelled is final.
 * - Renew: active only; the new term must start after the current term's start (D-A). */
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Paper, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useResponsibleOptions } from "./queries";
import type {
  InsurancePolicyDetail, InsurancePolicyRenewInput, InsurancePolicyUpdateInput, PolicyAction, PremiumFrequency,
  RenewalDecision,
} from "./clientPolicyApi";
import {
  FREQUENCY_LABEL, POLICY_EVENT_LABEL, isIsoDate, RENEWAL_STATUS_LABEL, expiryText, formatAmount, formatDate, isVersionConflict,
  portalUrlError, responsibleOptionLabel, serverFieldError, unplacedFieldErrors,
} from "./clientPolicyLabels";
import {
  useInsurancePolicy, useInsurancePolicyAction, useInsurancePolicyHistory, useReloadInsurancePolicy,
  useRenewInsurancePolicy,
  useSetRenewalDate, useRenewalDecision, useRenewalSummary, useUpdateInsurancePolicy,
} from "./clientPolicyQueries";
import { ConfirmDialog, Facts, HistoryList, PageLoading, PolicyStatusChip, RenewalChip, SuccessNote } from "./ClientPolicyShared";
import { TermFields, validateTerm, type TermValues } from "./PolicyFormDialog";
import { PremiumInstallmentsPanel } from "./PremiumInstallmentsPanel";

function ConflictAlert({ what, onReload }: { what: string; onReload: () => void }) {
  return (
    <Alert severity="warning" role="alert" action={<Button color="inherit" size="small" onClick={onReload}>Reload latest version</Button>}>
      This {what} was changed by someone else. Reload the latest version, then try again.
    </Alert>
  );
}

/** The day after a YYYY-MM-DD date. */
function nextDay(value: string): string {
  const d = new Date(`${value}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

/** One year minus a day after `start` (a usual annual term), as a starting suggestion only. */
function yearEnd(start: string): string {
  const d = new Date(`${start}T00:00:00Z`);
  d.setUTCFullYear(d.getUTCFullYear() + 1);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

export function validateRenewal(v: TermValues, currentStart: string): Partial<Record<keyof TermValues, string>> {
  const errors = validateTerm(v, { numberRequired: false });
  if (!errors.start_date && v.start_date <= currentStart) {
    errors.start_date = `The renewal must start after the current term's start date (${formatDate(currentStart)}).`;
  }
  return errors;
}

export function RenewDialog({ policy, onClose, onRenewed }: {
  policy: InsurancePolicyDetail; onClose: () => void; onRenewed: (p: InsurancePolicyDetail) => void;
}) {
  const term = policy.current_term!;
  const renew = useRenewInsurancePolicy(policy.id);
  const reload = useReloadInsurancePolicy(policy.id);
  const start = nextDay(term.expiry_date);
  const [v, setV] = useState<TermValues>({
    policy_number: "", premium_amount: "", premium_frequency: term.premium_frequency,
    sum_insured: term.sum_insured_input || term.sum_insured || "", start_date: start, expiry_date: yearEnd(start),
  });
  const [errors, setErrors] = useState<Partial<Record<keyof TermValues, string>>>({});
  const [renewedOn, setRenewedOn] = useState(""); // blank = today (IST, set by the server)
  const errorFor = (f: keyof TermValues) => errors[f] ?? serverFieldError(renew.error, f);
  const conflict = isVersionConflict(renew.error);
  const fields = ["policy_number", "premium_amount", "premium_frequency", "sum_insured", "start_date", "expiry_date", "renewal_date", "renewed_on"] as const;
  const extra = unplacedFieldErrors(renew.error, fields);

  const submit = () => {
    const found = validateRenewal(v, term.start_date);
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: InsurancePolicyRenewInput = {
      version: policy.version,
      premium_amount: v.premium_amount.trim(),
      premium_frequency: v.premium_frequency as PremiumFrequency,
      sum_insured: v.sum_insured.trim() || null,
      start_date: v.start_date,
      expiry_date: v.expiry_date,
    };
    if (v.policy_number.trim()) input.policy_number = v.policy_number.trim();
    if (v.renewal_date) input.renewal_date = v.renewal_date; // blank: the server rolls the old date forward
    if (renewedOn) input.renewed_on = renewedOn;
    renew.mutate(input, { onSuccess: onRenewed });
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="renew-title">
      <DialogTitle id="renew-title">Renew policy {term.policy_number}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <Alert severity="info">
            Renewing adds term #{term.sequence + 1}. Term #{term.sequence} ({formatDate(term.start_date)} to {formatDate(term.expiry_date)}) is kept unchanged.
          </Alert>
          <TermFields v={v} numberRequired={false} errorFor={errorFor}
            set={(f, value) => { setV((prev) => ({ ...prev, [f]: value })); if (errors[f]) setErrors((prev) => ({ ...prev, [f]: undefined })); }}
            numberLabel="New policy number"
            numberHelper={`Leave blank to keep ${term.policy_number}. A number used by another policy, now or earlier, is refused.`}
            startDateHelper={`Use YYYY-MM-DD (for example 2021-06-01). The new term must start after ${formatDate(term.start_date)}.`} />
          <TextField type="date" label="Renewal completed on" value={renewedOn} slotProps={{ inputLabel: { shrink: true } }}
            onChange={(e) => setRenewedOn(e.target.value)} error={!!serverFieldError(renew.error, "renewed_on")}
            helperText={serverFieldError(renew.error, "renewed_on") ?? "Leave blank for today. Used for on-time renewal reporting; cannot be in the future."} />
          {conflict && <ConflictAlert what="policy" onReload={() => { reload(); onClose(); }} />}
          {extra.length > 0 && <Alert severity="error" role="alert">{extra.join(" ")}</Alert>}
          {!conflict && !extra.length && !fields.some((f) => serverFieldError(renew.error, f)) && <ApiErrorAlert error={renew.error} />}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={renew.isPending || conflict}>Renew policy</Button>
      </DialogActions>
    </Dialog>
  );
}

/** Record or correct the renewal date of the current term. Start and expiry are never touched. */
function RenewalDateDialog({ policy, onClose, onSaved }: {
  policy: InsurancePolicyDetail; onClose: () => void; onSaved: () => void;
}) {
  const term = policy.current_term!;
  const save = useSetRenewalDate(policy.id);
  const reload = useReloadInsurancePolicy(policy.id);
  const [date, setDate] = useState(term.renewal_date ?? "");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const conflict = isVersionConflict(save.error);
  const submit = () => {
    if (!isIsoDate(date)) { setError("Enter the renewal date."); return; }
    if (date < term.start_date) { setError("The renewal date cannot be before the start date."); return; }
    setError(null);
    save.mutate({ version: policy.version, renewal_date: date, reason: reason.trim() }, { onSuccess: onSaved });
  };
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="renewal-date-title">
      <DialogTitle id="renewal-date-title">Renewal date, policy {term.policy_number}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Alert severity="info">
            The renewal date drives reminders, the renewal case due date and the Renewal Sheet. The start date ({formatDate(term.start_date)})
            and expiry date ({formatDate(term.expiry_date)}) are not changed. An open renewal case moves to the new date; the old value stays in the history.
          </Alert>
          <TextField type="date" size="small" label="Renewal date" value={date} slotProps={{ inputLabel: { shrink: true } }}
            error={!!error || !!serverFieldError(save.error, "renewal_date")}
            helperText={error ?? serverFieldError(save.error, "renewal_date")} onChange={(e) => setDate(e.target.value)} />
          <TextField size="small" label="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />
          {conflict && <ConflictAlert what="policy" onReload={() => { reload(); onClose(); }} />}
          {!conflict && !serverFieldError(save.error, "renewal_date") && <ApiErrorAlert error={save.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={save.isPending || conflict}>Save renewal date</Button>
      </DialogActions>
    </Dialog>
  );
}

/** D-C: only the responsible employee and the portal details can change after creation. */
function EditPolicyDialog({ policy, onClose, onSaved }: {
  policy: InsurancePolicyDetail; onClose: () => void; onSaved: (p: InsurancePolicyDetail) => void;
}) {
  const people = useResponsibleOptions();
  const update = useUpdateInsurancePolicy(policy.id);
  const reload = useReloadInsurancePolicy(policy.id);
  const initial = {
    responsible_employee: policy.responsible_employee ? String(policy.responsible_employee.id) : "",
    portal_name: policy.portal_name, portal_url: policy.portal_url,
  };
  const [v, setV] = useState(initial);
  const [errors, setErrors] = useState<Partial<Record<keyof typeof initial, string>>>({});
  const errorFor = (f: keyof typeof initial) => errors[f] ?? serverFieldError(update.error, f);
  const conflict = isVersionConflict(update.error);
  const rows = [...(people.data ?? [])];
  const current = policy.responsible_employee;
  if (current && !rows.some((p) => p.id === current.id)) rows.push(current);

  const submit = () => {
    const found: typeof errors = {};
    const url = portalUrlError(v.portal_url);
    if (url) found.portal_url = url;
    if (v.portal_name.trim().length > 120) found.portal_name = "At most 120 characters.";
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: InsurancePolicyUpdateInput = { version: policy.version };
    if (v.responsible_employee !== initial.responsible_employee) input.responsible_employee = v.responsible_employee ? Number(v.responsible_employee) : null;
    if (v.portal_name.trim() !== initial.portal_name) input.portal_name = v.portal_name.trim();
    if (v.portal_url.trim() !== initial.portal_url) input.portal_url = v.portal_url.trim();
    if (Object.keys(input).length === 1) {
      setErrors({ portal_name: "Nothing was changed." });
      return;
    }
    update.mutate(input, { onSuccess: onSaved });
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="edit-policy-title">
      <DialogTitle id="edit-policy-title">Edit policy details</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography color="text.secondary">Client, insurer, insurance type and term details cannot be changed. Use Renew for a new term.</Typography>
          <TextField select size="small" label="Responsible employee" value={v.responsible_employee}
            error={!!errorFor("responsible_employee")} helperText={errorFor("responsible_employee")}
            onChange={(e) => setV({ ...v, responsible_employee: e.target.value })}>
            <MenuItem value="">None</MenuItem>
            {rows.map((p) => <MenuItem key={p.id} value={String(p.id)}>{responsibleOptionLabel(p, people.data ?? [])}</MenuItem>)}
          </TextField>
          <TextField size="small" label="Company name" value={v.portal_name} error={!!errorFor("portal_name")}
            helperText={errorFor("portal_name")} onChange={(e) => setV({ ...v, portal_name: e.target.value })} />
          <TextField size="small" label="Company URL" value={v.portal_url} error={!!errorFor("portal_url")}
            helperText={errorFor("portal_url") ?? "https:// only. Never enter usernames or passwords."}
            onChange={(e) => setV({ ...v, portal_url: e.target.value })} />
          {conflict && <ConflictAlert what="policy" onReload={() => { reload(); onClose(); }} />}
          {!conflict && !["responsible_employee", "portal_name", "portal_url"].some((f) => serverFieldError(update.error, f)) &&
            <ApiErrorAlert error={update.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={update.isPending || conflict}>Save changes</Button>
      </DialogActions>
    </Dialog>
  );
}

const ACTION_TEXT: Record<PolicyAction, { title: string; confirm: string; body: string; done: string; danger: boolean }> = {
  lapse: { title: "Mark this policy lapsed?", confirm: "Mark lapsed", danger: true, done: "Policy marked lapsed.",
    body: "Use this when the policy expired and was not renewed. A lapsed policy can be reinstated later." },
  cancel: { title: "Cancel this policy?", confirm: "Cancel policy", danger: true, done: "Policy cancelled.",
    body: "Cancellation is final: a cancelled policy cannot be reinstated or renewed." },
  reinstate: { title: "Reinstate this policy?", confirm: "Reinstate", danger: false, done: "Policy reinstated.",
    body: "The policy becomes active again with its current term. Renew it if a new term has started." },
};

const DECISION_TEXT = {
  decline: { title: "Client declined renewal", confirm: "Record decline", done: "Renewal recorded as declined.",
    body: "Record that the client refused to renew this term. No new term is created and the policy is not marked renewed. The policy's own status does not change; mark it lapsed after expiry as usual.",
    label: "Reason the client declined" },
  reopen: { title: "Reopen this renewal", confirm: "Reopen renewal", done: "Renewal reopened: it is pending again.",
    body: "Use this when the client changes their mind or the decline was recorded by mistake. The decline stays in the history.",
    label: "Reason for reopening" },
} as const;

/** Decline (client refused) or reopen. The reason is mandatory; the server checks it too. */
export function RenewalDecisionDialog({ policy, decision, onClose, onDone }: {
  policy: InsurancePolicyDetail; decision: RenewalDecision; onClose: () => void; onDone: (message: string) => void;
}) {
  const mutation = useRenewalDecision(policy.id);
  const reload = useReloadInsurancePolicy(policy.id);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const text = DECISION_TEXT[decision];
  const conflict = isVersionConflict(mutation.error);
  const fieldError = error ?? serverFieldError(mutation.error, "reason");

  const submit = () => {
    const trimmed = reason.trim();
    if (!trimmed) { setError("Enter the reason."); return; }
    if (trimmed.length > 1000) { setError("At most 1000 characters."); return; }
    mutation.mutate({ decision, version: policy.version, reason: trimmed }, { onSuccess: () => onDone(text.done) });
  };

  return (
    <Dialog open onClose={mutation.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="decision-title">
      <DialogTitle id="decision-title">{text.title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography color="text.secondary">{text.body}</Typography>
          <TextField label={text.label} required multiline minRows={3} value={reason} autoFocus
            error={!!fieldError} helperText={fieldError ?? "Saved in the policy history with your name and the time."}
            onChange={(e) => { setReason(e.target.value); setError(null); }} />
          {conflict && <ConflictAlert what="policy" onReload={() => { reload(); onClose(); }} />}
          {!conflict && !serverFieldError(mutation.error, "reason") && <ApiErrorAlert error={mutation.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={mutation.isPending}>Go back</Button>
        <Button variant="contained" color={decision === "decline" ? "error" : "primary"} onClick={submit}
          disabled={mutation.isPending || conflict}>{text.confirm}</Button>
      </DialogActions>
    </Dialog>
  );
}

export function PolicyDetailPage() {
  const id = Number(useParams().id);
  const policy = useInsurancePolicy(id);
  const history = useInsurancePolicyHistory(id);
  const today = useRenewalSummary("").data?.as_of; // the server's IST date, not the device clock
  const act = useInsurancePolicyAction(id);
  const reload = useReloadInsurancePolicy(id);
  const [dialog, setDialog] = useState<"edit" | "renew" | "renewal-date" | PolicyAction | RenewalDecision | null>(null);
  const [done, setDone] = useState<string | null>(null);

  if (policy.isLoading) return <PageLoading label="Loading policy" />;
  if (policy.isError || !policy.data) {
    return (
      <Stack spacing={2}>
        <ApiErrorAlert error={policy.error ?? new Error("missing")} />
        <Button component={RouterLink} to="/insurance/policies" sx={{ alignSelf: "flex-start" }}>Back to policies</Button>
      </Stack>
    );
  }
  const p = policy.data;
  const term = p.current_term;
  const expired = !!(term && today && term.expiry_date < today);
  const active = p.status === "ACTIVE";
  const open = (next: typeof dialog) => { act.reset(); setDone(null); setDialog(next); };
  const portalUrl = p.portal_url || p.company.portal_url;
  const portalName = p.portal_name || p.company.portal_name || portalUrl;
  const actionConflict = isVersionConflict(act.error);
  const actionRefused = act.error instanceof ApiError && act.error.code === "invalid_state";
  const declined = p.renewal_status === "DECLINED";
  const closedOutcome = p.renewal_status === "LOST" || p.renewal_status === "NOT_APPLICABLE";
  const canDecide = !!term && (p.status === "ACTIVE" || p.status === "LAPSED");

  return (
    <Stack spacing={2}>
      <Link component={RouterLink} to="/insurance/policies" sx={{ alignSelf: "flex-start" }}>← Insurance policies</Link>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ justifyContent: "space-between", alignItems: { md: "center" } }}>
        <Box>
          <Typography variant="h2" component="h1">Policy {term?.policy_number ?? `#${p.id}`}</Typography>
          <Typography color="text.secondary">{p.company.name} · {p.insurance_type_display} · {p.client.name}</Typography>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <PolicyStatusChip status={p.status} />
            <RenewalChip status={p.renewal_status} />
            {term && active && <Typography color={expired ? "warning.main" : "text.secondary"}>{expiryText(today, term.expiry_date)}</Typography>}
          </Stack>
        </Box>
        <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap" }}>
          <Button variant="outlined" onClick={() => open("edit")}>Edit details</Button>
          {term && p.status !== "CANCELLED" && <Button variant="outlined" onClick={() => open("renewal-date")}>Set renewal date</Button>}
          {active && term && !declined && !closedOutcome && <Button variant="contained" onClick={() => open("renew")}>Renew</Button>}
          {canDecide && !declined && !closedOutcome && <Button color="error" variant="outlined" onClick={() => open("decline")}>Client declined renewal</Button>}
          {canDecide && declined && <Button variant="outlined" onClick={() => open("reopen")}>Reopen renewal</Button>}
          {active && term && expired && <Button color="warning" onClick={() => open("lapse")}>Mark lapsed</Button>}
          {active && term && !expired && today && <Button color="error" onClick={() => open("cancel")}>Cancel policy</Button>}
          {p.status === "LAPSED" && <Button variant="contained" onClick={() => open("reinstate")}>Reinstate</Button>}
        </Stack>
      </Stack>
      <SuccessNote message={done} onClose={() => setDone(null)} />
      {p.status === "LAPSED" && <Alert severity="warning">This policy has lapsed. Reinstate it before renewing.</Alert>}
      {declined && p.renewal_declined && (
        <Alert severity="error" role="status">
          Renewal declined by the client: {p.renewal_declined.reason} (recorded by {p.renewal_declined.declined_by_name ?? "—"}, <DateTimeText value={p.renewal_declined.declined_at} />). Reopen the renewal before renewing.
        </Alert>
      )}
      {p.status === "CANCELLED" && <Alert severity="info">This policy is cancelled. It cannot be renewed or reinstated.</Alert>}
      {closedOutcome && p.status !== "CANCELLED" && (
        <Alert severity="warning">The renewal of this term is closed as {RENEWAL_STATUS_LABEL[p.renewal_status].toLowerCase()}. Reopen it on the renewal case before renewing.</Alert>
      )}
      <Paper sx={{ p: 2 }}>
        <Facts rows={[
          ["Client", <Link key="c" component={RouterLink} to={`/insurance/clients/${p.client.id}`}>{p.client.name}</Link>],
          ["Insurance company", p.company.name],
          ["Insurance type", p.insurance_type_display],
          ["Policy number", term?.policy_number ?? "—"],
          ["Annual premium", term ? `${formatAmount(term.premium_amount)} (${FREQUENCY_LABEL[term.premium_frequency]})` : "—"],
          ["Sum insured", formatAmount(term?.sum_insured)],
          ["Current term", term ? `#${term.sequence}: ${formatDate(term.start_date)} to ${formatDate(term.expiry_date)}` : "—"],
          ["Renewal date", term
            ? (term.renewal_date
              ? formatDate(term.renewal_date)
              : <Typography key="rd" component="span" color="warning.main">Not recorded: reminders and the Renewal Sheet use the expiry date ({formatDate(term.expiry_date)})</Typography>)
            : "—"],
          ["Renewal", <RenewalChip key="r" status={p.renewal_status} />],
          ["Renewal case", p.renewal_case_id
            ? <Link key="rc" component={RouterLink} to={`/insurance/renewals/cases/${p.renewal_case_id}`}>Open renewal case #{p.renewal_case_id}</Link>
            : "Opens 30 days before expiry"],
          ["Responsible", p.responsible_employee?.full_name ?? "—"],
          ["Company URL", portalUrl ? <Link key="p" href={portalUrl} target="_blank" rel="noopener noreferrer">{portalName}</Link> : (portalName || "—")],
          ["Last updated", <DateTimeText key="u" value={p.updated_at} />],
        ]} />
      </Paper>
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Terms</Typography>
        <TableContainer>
          <Table size="small" aria-label="Policy terms">
            <TableHead>
              <TableRow>
                <TableCell>#</TableCell><TableCell>Policy number</TableCell><TableCell>Period</TableCell><TableCell>Renewal date</TableCell>
                <TableCell>Annual premium</TableCell><TableCell>Frequency</TableCell><TableCell>Sum insured</TableCell><TableCell>Renewed on</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {[...p.terms].sort((a, b) => b.sequence - a.sequence).map((t) => (
                <TableRow key={t.id} selected={t.id === term?.id}>
                  <TableCell>{t.sequence}{t.id === term?.id ? " (current)" : ""}</TableCell>
                  <TableCell>{t.policy_number}</TableCell>
                  <TableCell>{formatDate(t.start_date)} to {formatDate(t.expiry_date)}</TableCell>
                  <TableCell>{t.renewal_date ? formatDate(t.renewal_date) : "—"}</TableCell>
                  <TableCell>{formatAmount(t.premium_amount)}</TableCell>
                  <TableCell>{FREQUENCY_LABEL[t.premium_frequency]}</TableCell>
                  <TableCell>{formatAmount(t.sum_insured)}</TableCell>
                  <TableCell>{formatDate(t.renewed_on)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>
      <PremiumInstallmentsPanel policyId={p.id} />
      <HistoryList label="Policy history" rows={history.data} eventLabels={POLICY_EVENT_LABEL} loading={history.isLoading} error={history.error} />

      {dialog === "edit" && <EditPolicyDialog policy={p} onClose={() => setDialog(null)} onSaved={() => { setDialog(null); setDone("Policy details saved."); }} />}
      {dialog === "renewal-date" && term && (
        <RenewalDateDialog policy={p} onClose={() => setDialog(null)}
          onSaved={() => { setDialog(null); setDone("Renewal date saved."); }} />
      )}
      {dialog === "renew" && term && (
        <RenewDialog policy={p} onClose={() => setDialog(null)}
          onRenewed={(saved) => { setDialog(null); setDone(`Renewed: term #${saved.current_term?.sequence} added.`); }} />
      )}
      {(dialog === "decline" || dialog === "reopen") && (
        <RenewalDecisionDialog policy={p} decision={dialog} onClose={() => setDialog(null)}
          onDone={(message) => { setDialog(null); setDone(message); }} />
      )}
      {(dialog === "lapse" || dialog === "cancel" || dialog === "reinstate") && (
        <ConfirmDialog title={ACTION_TEXT[dialog].title} confirmLabel={ACTION_TEXT[dialog].confirm} danger={ACTION_TEXT[dialog].danger}
          pending={act.isPending} error={actionConflict ? undefined : act.error} onClose={() => setDialog(null)}
          onConfirm={() => {
            const action = dialog;
            act.mutate({ action, version: p.version }, { onSuccess: () => { setDialog(null); setDone(ACTION_TEXT[action].done); } });
          }}>
          {ACTION_TEXT[dialog].body}
          {actionConflict && <Box sx={{ mt: 2 }}><ConflictAlert what="policy" onReload={() => { reload(); setDialog(null); }} /></Box>}
          {actionRefused && <Box component="span" sx={{ display: "block", mt: 1 }}>Reload the page to see the policy's current state.</Box>}
        </ConfirmDialog>
      )}
    </Stack>
  );
}
