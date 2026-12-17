/** Completion evidence. There is NO verifier: when the processing employee submits valid evidence the
 * server validates the product rules, marks the prospect Verified and Completed, creates / links the
 * client and credits the source employee in the same request. A failed check shows the exact
 * problem and nothing is completed; the employee corrects and submits again. */
import { Alert, Box, Button, Checkbox, FormControlLabel, MenuItem, Paper, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { PREMIUM_FREQUENCIES, serverFieldError, unplacedFieldErrors } from "../insurance/clientPolicyLabels";
import { useInsuranceCompanies } from "../insurance/clientPolicyQueries";
import { sourcingApi, type EvidenceInput, type EvidenceResult, type Workspace } from "./sourcingApi";

const TEXT = {
  LOAN: { ref: "Loan / disbursement reference no.", date: "Disbursement date", amount: "Disbursed amount (₹)", cat: "Loan product / type" },
  SIP: { ref: "SIP folio / transaction reference", date: "First instalment cleared on", amount: "", cat: "Scheme / fund house (optional)" },
  LUMPSUM: { ref: "Transaction / reference number", date: "Credit date", amount: "Amount credited (₹)", cat: "Fund house / PMS / AIF category" },
} as const;

export function EvidencePanel({ ws }: { ws: Workspace }) {
  const qc = useQueryClient();
  const [done, setDone] = useState<EvidenceResult | null>(null);
  const m = useMutation({
    mutationFn: (body: EvidenceInput) => sourcingApi.submitEvidence(ws.id, body),
    onSuccess: (r) => { setDone(r); qc.invalidateQueries({ queryKey: ["sourcing"] }); },
  });
  const product = ws.info.product;
  const waitingForRm = (product === "SIP" || product === "LUMPSUM") && !ws.info.client_owner;
  return (
    <Paper id="evidence-form" tabIndex={-1} sx={{ p: 1.5 }} aria-labelledby="evidence-title">
      <Typography id="evidence-title" variant="h3" component="h2">Submit completion evidence</Typography>
      <Alert severity="info" sx={{ my: 0.5, py: 0 }}>
        Valid evidence completes this prospect automatically: it is verified by the system, the client is created or linked, and
        {" "}{ws.info.source_employee ? `${ws.info.source_employee.full_name} is credited` : "no sourcing credit is given because an Admin created this lead"}. No one else needs to approve it.
      </Alert>
      {waitingForRm && <Alert severity="warning" role="alert" sx={{ mb: 1 }}>Select the Relationship Manager above before submitting evidence.</Alert>}
      {done && (
        <Alert severity="success" role="status" sx={{ mb: 1 }}>
          Verified and completed{done.client ? `. Client ${done.client.code} (${done.client.name}) ${done.client.linked ? "linked" : "created"}` : ""}
          {done.credit ? `. Credit ${done.credit.amount} recorded for the source employee` : ""}.
        </Alert>
      )}
      {product === "INSURANCE"
        ? <InsuranceForm ws={ws} m={m} />
        : <SimpleForm product={product} m={m} disabled={waitingForRm} />}
    </Paper>
  );
}

type M = ReturnType<typeof useMutation<EvidenceResult, Error, EvidenceInput>>;
const dateProps = { inputLabel: { shrink: true } };
/** Compact two-column grid (one column on a phone): related fields sit side by side, alerts and the button span the row. */
const GRID = { display: "grid", gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" }, gap: 1.5 } as const;
const FULL = { gridColumn: "1 / -1" } as const;
const FIELDS = ["reference", "event_date", "amount", "instalment_amount", "category", "proof_ref", "crm_transaction", "client_owner"];

function SimpleForm({ product, m, disabled }: { product: "LOAN" | "SIP" | "LUMPSUM"; m: M; disabled: boolean }) {
  const t = TEXT[product];
  const [v, setV] = useState({ reference: "", event_date: "", amount: "", category: "", folio_no: "", proof_ref: "", crm_transaction: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const set = (k: keyof typeof v, value: string) => setV((p) => ({ ...p, [k]: value }));
  const amountField = product === "SIP" ? "instalment_amount" : "amount";
  const err = (f: string) => errors[f] ?? serverFieldError(m.error, f);
  const submit = () => {
    const found: Record<string, string> = {};
    if (!v.reference.trim()) found.reference = `Enter the ${t.ref.toLowerCase()}.`;
    if (!v.event_date) found.event_date = `Enter the ${t.date.toLowerCase()}.`;
    if (!v.amount.trim()) found[amountField] = product === "SIP" ? "Enter the monthly instalment." : `Enter the ${t.amount.toLowerCase()}.`;
    if (product !== "SIP" && !v.category.trim()) found.category = `Enter the ${t.cat.toLowerCase()}.`;
    if (!v.proof_ref.trim()) found.proof_ref = "Add the supporting proof reference (file name, link or note).";
    setErrors(found);
    if (Object.keys(found).length) return;
    m.mutate({
      reference: v.reference.trim(), event_date: v.event_date, category: v.category.trim(), proof_ref: v.proof_ref.trim(),
      ...(product === "SIP" ? { instalment_amount: v.amount.trim(), folio_no: v.folio_no.trim() } : { amount: v.amount.trim() }),
      crm_transaction: v.crm_transaction.trim() ? Number(v.crm_transaction) : null,
    });
  };
  const extra = unplacedFieldErrors(m.error, FIELDS);
  return (
    <Box sx={GRID}>
      <TextField size="small" required label={t.ref} value={v.reference} error={!!err("reference")} helperText={err("reference")} onChange={(e) => set("reference", e.target.value)} />
      <TextField size="small" required type="date" label={t.date} value={v.event_date} slotProps={dateProps}
        error={!!err("event_date")} helperText={err("event_date")} onChange={(e) => set("event_date", e.target.value)} />
      <TextField size="small" required label={product === "SIP" ? "Monthly instalment (₹)" : t.amount} value={v.amount}
        error={!!err(amountField)} helperText={err(amountField)} onChange={(e) => set("amount", e.target.value)} />
      {product === "SIP" && <TextField size="small" label="Folio number (optional)" value={v.folio_no} onChange={(e) => set("folio_no", e.target.value)} />}
      <TextField size="small" required={product !== "SIP"} label={t.cat} value={v.category} error={!!err("category")} helperText={err("category")} onChange={(e) => set("category", e.target.value)} />
      <TextField size="small" required label="Supporting proof (file name, link or note)" sx={FULL} value={v.proof_ref}
        error={!!err("proof_ref")} helperText={err("proof_ref")} onChange={(e) => set("proof_ref", e.target.value)} />
      <TextField size="small" label="CRM transaction number (optional)" value={v.crm_transaction}
        error={!!err("crm_transaction")} helperText={err("crm_transaction") ?? "Only a transaction already verified in the CRM, with the same amount, date and reference."}
        onChange={(e) => set("crm_transaction", e.target.value.replace(/\D/g, ""))} />
      {extra.length > 0 && <Alert severity="error" role="alert" sx={FULL}>{extra.join(" ")}</Alert>}
      {!extra.length && !FIELDS.some((f) => serverFieldError(m.error, f)) && <Box sx={FULL}><ApiErrorAlert error={m.error} /></Box>}
      <Button variant="contained" onClick={submit} disabled={m.isPending || disabled} sx={{ ...FULL, justifySelf: "start" }}>
        Submit evidence and complete
      </Button>
    </Box>
  );
}

function InsuranceForm({ ws, m }: { ws: Workspace; m: M }) {
  const companies = useInsuranceCompanies(true);
  const [v, setV] = useState({
    mobile: ws.info.mobile, email: "", company: "", policy_number: "", premium_amount: ws.info.expected_value ?? "",
    premium_frequency: "ANNUAL", sum_insured: "", start_date: "", expiry_date: "", renewal_date: "", policy_issued_on: "",
    evidence_ref: "", confirmed: false,
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const set = (k: keyof typeof v, value: string | boolean) => setV((p) => ({ ...p, [k]: value }));
  const err = (k: string) => errors[k] ?? serverFieldError(m.error, `policy.${k}`) ?? serverFieldError(m.error, `client.${k}`) ?? serverFieldError(m.error, k);
  const submit = () => {
    const found: Record<string, string> = {};
    if (!v.confirmed) found.confirmed = "Confirm that the policy has been issued.";
    if (!v.company) found.company = "Choose the insurer.";
    if (!v.policy_number.trim()) found.policy_number = "Enter the issued policy number.";
    if (!v.premium_amount.trim()) found.premium_amount = "Enter the first-year premium.";
    if (!v.start_date) found.start_date = "Enter the start date.";
    if (!v.expiry_date) found.expiry_date = "Enter the expiry date.";
    if (!v.policy_issued_on) found.policy_issued_on = "Enter the issue date.";
    if (!v.evidence_ref.trim()) found.evidence_ref = "Add the policy copy / evidence reference.";
    setErrors(found);
    if (Object.keys(found).length) return;
    m.mutate({
      confirm_policy_issued: true,
      client: { mobile: v.mobile.trim(), email: v.email.trim() },
      policy: {
        company: Number(v.company), policy_number: v.policy_number.trim(), premium_amount: v.premium_amount.trim(),
        premium_frequency: v.premium_frequency, sum_insured: v.sum_insured.trim() || null, start_date: v.start_date,
        expiry_date: v.expiry_date, renewal_date: v.renewal_date || null, policy_issued_on: v.policy_issued_on,
        evidence_ref: v.evidence_ref.trim(),
      },
    });
  };
  const field = (k: keyof typeof v, label: string, props: Record<string, unknown> = {}) => (
    <TextField size="small" label={label} value={String(v[k])} error={!!err(k)} helperText={err(k)}
      onChange={(e) => set(k, e.target.value)} {...props} />
  );
  return (
    <Box sx={GRID}>
      <Typography variant="body2" sx={FULL}>The Insurance Client and policy are created by the existing Convert to Client service; no second client or policy is ever made.</Typography>
      {field("mobile", "Client mobile", { required: true })}
      {field("email", "Client email (optional)")}
      <TextField select size="small" required label="Insurer" value={v.company} error={!!err("company")} helperText={err("company")}
        onChange={(e) => set("company", e.target.value)}>
        {(companies.data ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
      </TextField>
      {field("policy_number", "Policy number", { required: true })}
      {field("premium_amount", "First-year premium (₹)", { required: true })}
      <TextField select size="small" label="Premium frequency" value={v.premium_frequency} onChange={(e) => set("premium_frequency", e.target.value)}>
        {PREMIUM_FREQUENCIES.map((f) => <MenuItem key={f.value} value={f.value}>{f.label}</MenuItem>)}
      </TextField>
      {field("sum_insured", "Sum insured (₹, optional)")}
      {field("policy_issued_on", "Policy issued on", { type: "date", required: true, slotProps: dateProps })}
      {field("start_date", "Start date", { type: "date", required: true, slotProps: dateProps })}
      {field("expiry_date", "Expiry date", { type: "date", required: true, slotProps: dateProps })}
      {field("renewal_date", "Renewal date (optional)", { type: "date", slotProps: dateProps })}
      {field("evidence_ref", "Policy copy / evidence (file name, link or note)", { required: true, sx: FULL })}
      <FormControlLabel sx={FULL} control={<Checkbox checked={v.confirmed} onChange={(e) => set("confirmed", e.target.checked)} />}
        label="The purchase is confirmed and the policy has been issued." />
      {errors.confirmed && <Alert severity="error" sx={FULL}>{errors.confirmed}</Alert>}
      <Box sx={FULL}><ApiErrorAlert error={m.error} /></Box>
      <Button variant="contained" onClick={submit} disabled={m.isPending} sx={{ ...FULL, justifySelf: "start" }}>Submit evidence and complete</Button>
    </Box>
  );
}
