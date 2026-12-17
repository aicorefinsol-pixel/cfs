/** Business received for an Insurance client.
 * Verifying a CRM Business Transaction links no Insurance record: it creates Insurance work
 * (InsuranceWorkPage.tsx). A CRM relationship exists only after an independent reviewer's
 * decision; receipts linked automatically before that rule are kept but are not verified. The
 * RM and date always come from the CRM record.
 * Nothing here creates a policy, and the CRM records are never changed. */
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import type { BusinessReceipt, BusinessReceiptCorrection, InsuranceClient } from "./clientPolicyApi";
import { formatAmount, formatDate, isVersionConflict, serverFieldError } from "./clientPolicyLabels";
import { useClientBusinessReceipts, useCorrectBusinessReceipt, useInsuranceCompanies } from "./clientPolicyQueries";
import { SuccessNote } from "./ClientPolicyShared";
import { customTypeError } from "./PolicyFormDialog";
import { useInsuranceOptions } from "./queries";

const CRM_STATUS: Record<string, string> = { VERIFIED: "verified", REVERSED: "reversed in CRM" };

/** 5 Nov 2026: the verified amount, read only from the CRM record (never from the editable
 * policy details). "—" when the receipt has no CRM record. */
export function verifiedAmount(r: BusinessReceipt): string {
  const t = r.source_transaction;
  if (!t || t.amount === undefined) return "—";
  const freq = t.frequency_display ? ` (${t.frequency_display})` : "";
  const annual = t.annualized_amount !== undefined && t.annualized_amount !== t.amount
    ? `; ${formatAmount(t.annualized_amount)} a year` : "";
  return `${formatAmount(t.amount)}${freq}${annual}`;
}

export function receiptSource(r: BusinessReceipt): string {
  const t = r.source_transaction;
  if (!t) return "Recorded by hand (before 4 Nov 2026)";
  const status = t.status ? CRM_STATUS[t.status] ?? t.status.toLowerCase() : "verified";
  const identity = r.identity_verified === false ? " — identity link not verified" : "";
  return `CRM business record ${t.external_ref} (${t.product}), ${status}${identity}`;
}

/** Correct a business receipt; the reason is mandatory and the old values stay in history.
 * The Business RM and the date come from the verified CRM record and are shown read only. */
export function CorrectReceiptDialog({ receipt, onClose, onDone }: { receipt: BusinessReceipt; onClose: () => void; onDone: () => void }) {
  const correct = useCorrectBusinessReceipt(receipt.id, receipt.client.id);
  const options = useInsuranceOptions();
  const companies = useInsuranceCompanies(true);
  const initial = {
    company: receipt.company ? String(receipt.company.id) : "", insurance_type: receipt.insurance_type ? String(receipt.insurance_type.id) : "",
    insurance_type_details: receipt.insurance_type_details, policy_details: receipt.policy_details,
  };
  const [v, setV] = useState(initial);
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const types = [...(options.data?.insurance_types ?? [])];
  if (receipt.insurance_type && !types.some((o) => o.id === receipt.insurance_type!.id)) types.push(receipt.insurance_type);
  const typeOption = types.find((o) => String(o.id) === v.insurance_type);
  const insurers = [...(companies.data ?? [])];
  if (receipt.company && !insurers.some((c) => c.id === receipt.company!.id)) insurers.push({ ...receipt.company, created_at: "", updated_at: "" });
  const conflict = isVersionConflict(correct.error);
  const errorFor = (f: string) => errors[f] ?? serverFieldError(correct.error, f);

  const submit = () => {
    const found: Record<string, string> = {};
    if (!reason.trim()) found.reason = "Enter the reason for the correction.";
    const custom = customTypeError(v.insurance_type_details, typeOption?.requires_details);
    if (v.insurance_type && custom) found.insurance_type_details = custom;
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: BusinessReceiptCorrection = { version: receipt.version, reason: reason.trim() };
    if (v.company !== initial.company) input.company = v.company ? Number(v.company) : null;
    if (v.insurance_type !== initial.insurance_type) input.insurance_type = v.insurance_type ? Number(v.insurance_type) : null;
    const details = typeOption?.requires_details ? v.insurance_type_details.trim() : "";
    if (details !== initial.insurance_type_details || input.insurance_type !== undefined) input.insurance_type_details = details;
    if (v.policy_details.trim() !== initial.policy_details) input.policy_details = v.policy_details.trim();
    if (Object.keys(input).length === 2) { setErrors({ reason: "Nothing was changed." }); return; }
    correct.mutate(input, { onSuccess: onDone });
  };
  const change = (f: keyof typeof initial, value: string) => { setV((p) => ({ ...p, [f]: value })); setErrors((p) => ({ ...p, [f]: "" })); };

  return (
    <Dialog open onClose={correct.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="correct-title">
      <DialogTitle id="correct-title">Correct business received</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography color="text.secondary">The previous values and your reason are kept in the client's history.</Typography>
          <Typography>Business RM: <strong>{receipt.referring_rm.full_name}</strong> · received on {formatDate(receipt.received_on)}</Typography>
          <Typography variant="caption" color="text.secondary">{receiptSource(receipt)}. The RM and date come from that record.</Typography>
          <TextField select size="small" label="Insurance company" value={v.company} onChange={(e) => change("company", e.target.value)}>
            <MenuItem value="">Not known yet</MenuItem>
            {insurers.map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Insurance type" value={v.insurance_type} onChange={(e) => change("insurance_type", e.target.value)}>
            <MenuItem value="">Not known yet</MenuItem>
            {types.map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.label}</MenuItem>)}
          </TextField>
          {typeOption?.requires_details && (
            <TextField size="small" required label="Custom insurance type" value={v.insurance_type_details}
              error={!!errorFor("insurance_type_details")} helperText={errorFor("insurance_type_details")} onChange={(e) => change("insurance_type_details", e.target.value)} />
          )}
          <TextField size="small" multiline minRows={2} label="Policy details" value={v.policy_details} onChange={(e) => change("policy_details", e.target.value)} />
          <TextField required multiline minRows={2} label="Reason for the correction" value={reason}
            error={!!errorFor("reason")} helperText={errorFor("reason")} onChange={(e) => { setReason(e.target.value); setErrors((p) => ({ ...p, reason: "" })); }} />
          {conflict && <Alert severity="warning" role="alert">This record was changed by someone else. Close and reopen it, then try again.</Alert>}
          {!conflict && !Object.keys(errors).some((k) => errors[k]) && !["reason", "insurance_type_details"].some((f) => serverFieldError(correct.error, f)) && <ApiErrorAlert error={correct.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={correct.isPending}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={correct.isPending || conflict}>Save correction</Button>
      </DialogActions>
    </Dialog>
  );
}

/** Client page section: every business received, with the RM and the verified record it came from.
 * Read only apart from the audited correction of company, type and policy details. */
export function BusinessReceiptsSection({ client }: { client: InsuranceClient }) {
  const receipts = useClientBusinessReceipts(client.id);
  const [correcting, setCorrecting] = useState<BusinessReceipt | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const rows = receipts.data ?? [];
  const columns: Column<BusinessReceipt>[] = [
    { key: "date", header: "Received on", render: (r) => formatDate(r.received_on) },
    { key: "rm", header: "Business RM", render: (r) => <strong>{r.referring_rm.full_name}</strong> },
    { key: "source", header: "Source", render: (r) => receiptSource(r) },
    { key: "amount", header: "Verified amount", render: (r) => verifiedAmount(r) },
    { key: "verified", header: "Verified by / on", render: (r) => r.source_transaction?.verified_at
      ? <span>{r.source_transaction.verified_by_name ?? "—"}, <DateTimeText value={r.source_transaction.verified_at} /></span>
      : "—" },
    { key: "company", header: "Insurance company", render: (r) => r.company?.name ?? "—" },
    { key: "type", header: "Insurance type", render: (r) => r.insurance_type_display || "—" },
    { key: "details", header: "Policy details", render: (r) => r.policy_details || "—" },
    { key: "by", header: "Recorded", render: (r) => <span>{r.created_by_name ?? "—"}, <DateTimeText value={r.created_at} /></span> },
    { key: "fix", header: "", render: (r) => <Button size="small" onClick={() => { setDone(null); setCorrecting(r); }} aria-label={`Correct business received on ${formatDate(r.received_on)}`}>Correct</Button> },
  ];
  return (
    <Box>
      <Typography variant="h3" component="h2" sx={{ mb: 0.5 }}>Business received from RMs</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        Business from a CRM record appears here only after its Insurance work item is completed.
      </Typography>
      <SuccessNote message={done} onClose={() => setDone(null)} />
      {receipts.isError && <ApiErrorAlert error={receipts.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption={`Business received for ${client.name}`} columns={columns} rows={rows} getRowId={(r) => r.id}
          loading={receipts.isLoading} total={rows.length} page={0} pageSize={Math.max(rows.length, 1)} onPageChange={() => undefined}
          emptyMessage="No verified business from an RM for this client yet." />
      </Box>
      {correcting && <CorrectReceiptDialog receipt={correcting} onClose={() => setCorrecting(null)} onDone={() => { setCorrecting(null); setDone("Correction saved."); }} />}
    </Box>
  );
}
