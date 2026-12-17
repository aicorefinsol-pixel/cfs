/** Convert to Client (Dec 2026): ONLY after the purchase is confirmed and the policy is ISSUED.
 * One server transaction creates the Insurance Client, the policy and the conversion record; the
 * original source employee is kept and credited. A proposal or quotation is not a conversion. */
import {
  Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack,
  TextField, Typography,
} from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, ApiError } from "../../api/apiClient";
import type { ProspectConversion, ProspectDetail } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { PREMIUM_FREQUENCIES, isIsoDate, serverFieldError } from "./clientPolicyLabels";
import { useInsuranceCompanies } from "./clientPolicyQueries";
import type { PremiumFrequency } from "./clientPolicyApi";

export interface ConvertProspectInput {
  version: number;
  confirm_policy_issued: boolean;
  client: { name?: string; mobile: string; email?: string; address?: string; remarks?: string; confirm_duplicate?: boolean };
  policy: {
    company: number; policy_number: string; premium_amount: string; premium_frequency: PremiumFrequency;
    sum_insured?: string | null; start_date: string; expiry_date: string; renewal_date?: string | null;
    policy_issued_on: string; evidence_ref?: string;
  };
}

export function useConvertProspect(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: ConvertProspectInput) =>
      api<ProspectConversion>(`/insurance/prospects/${id}/convert/`, { method: "POST", body: input }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["insurance"] }),
  });
}

type V = {
  mobile: string; email: string; company: string; policy_number: string; premium_amount: string;
  premium_frequency: PremiumFrequency | ""; sum_insured: string; start_date: string; expiry_date: string;
  renewal_date: string; policy_issued_on: string; evidence_ref: string; confirmed: boolean;
};

export function ConvertProspectDialog({ prospect, onClose, onDone }: {
  prospect: ProspectDetail; onClose: () => void; onDone: () => void;
}) {
  const convert = useConvertProspect(prospect.id);
  const companies = useInsuranceCompanies(true);
  const [v, setV] = useState<V>({
    mobile: "", email: "", company: "", policy_number: "", premium_amount: prospect.estimated_premium ?? "",
    premium_frequency: "", sum_insured: "", start_date: "", expiry_date: "", renewal_date: "", policy_issued_on: "",
    evidence_ref: "", confirmed: false,
  });
  const [errors, setErrors] = useState<Partial<Record<keyof V, string>>>({});
  const set = <K extends keyof V>(k: K, value: V[K]) => {
    setV((prev) => ({ ...prev, [k]: value }));
    if (errors[k]) setErrors((prev) => ({ ...prev, [k]: undefined }));
  };
  const err = (k: keyof V) => errors[k] ?? serverFieldError(convert.error, `policy.${k}`) ?? serverFieldError(convert.error, `client.${k}`);
  const date = { inputLabel: { shrink: true } };
  const duplicate = convert.error instanceof ApiError && convert.error.code === "duplicate_insurance_client";
  const [confirmDuplicate, setConfirmDuplicate] = useState(false);

  const submit = () => {
    const found: Partial<Record<keyof V, string>> = {};
    if (!v.confirmed) found.confirmed = "Confirm that the policy has been issued.";
    if (v.mobile.replace(/\D/g, "").length < 10) found.mobile = "Enter the client's 10-digit mobile number.";
    if (!v.company) found.company = "Choose the insurance company.";
    if (!v.policy_number.trim()) found.policy_number = "Enter the issued policy number.";
    if (!v.premium_amount.trim()) found.premium_amount = "Enter the first-year premium.";
    if (!v.premium_frequency) found.premium_frequency = "Choose the premium frequency.";
    if (!isIsoDate(v.start_date)) found.start_date = "Enter the start date.";
    if (!isIsoDate(v.expiry_date)) found.expiry_date = "Enter the expiry date.";
    if (!isIsoDate(v.policy_issued_on)) found.policy_issued_on = "Enter the date the policy was issued.";
    if (v.renewal_date && !isIsoDate(v.renewal_date)) found.renewal_date = "Enter a valid renewal date.";
    setErrors(found);
    if (Object.keys(found).length) return;
    convert.mutate({
      version: prospect.version,
      confirm_policy_issued: v.confirmed,
      client: { mobile: v.mobile.trim(), email: v.email.trim(), confirm_duplicate: confirmDuplicate },
      policy: {
        company: Number(v.company), policy_number: v.policy_number.trim(), premium_amount: v.premium_amount.trim(),
        premium_frequency: v.premium_frequency as PremiumFrequency, sum_insured: v.sum_insured.trim() || null,
        start_date: v.start_date, expiry_date: v.expiry_date, renewal_date: v.renewal_date || null,
        policy_issued_on: v.policy_issued_on, evidence_ref: v.evidence_ref.trim(),
      },
    }, { onSuccess: onDone });
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="convert-title">
      <DialogTitle id="convert-title">Convert {prospect.name} to a client</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <Alert severity="info">
            Convert only after the purchase is confirmed <strong>and the policy is issued</strong>. A proposal, quotation or
            verbal confirmation is not a conversion. This creates the client and the policy together and credits
            {prospect.source_employee ? ` ${prospect.source_employee.full_name}, who sourced this prospect,` : " the source employee"} for the first-year premium.
          </Alert>
          <Typography variant="subtitle2">Client</Typography>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField size="small" fullWidth required label="Mobile" value={v.mobile} error={!!err("mobile")} helperText={err("mobile")}
              onChange={(e) => set("mobile", e.target.value)} />
            <TextField size="small" fullWidth label="Email (optional)" value={v.email} onChange={(e) => set("email", e.target.value)} />
          </Stack>
          <Typography variant="subtitle2">Issued policy</Typography>
          <TextField select size="small" required label="Insurance company" value={v.company} error={!!err("company")}
            helperText={err("company")} onChange={(e) => set("company", e.target.value)}>
            {(companies.data ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
          </TextField>
          <TextField size="small" required label="Policy number" value={v.policy_number} error={!!err("policy_number")}
            helperText={err("policy_number")} onChange={(e) => set("policy_number", e.target.value)} />
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField size="small" fullWidth required label="First-year premium (₹)" value={v.premium_amount}
              error={!!err("premium_amount")} helperText={err("premium_amount")} onChange={(e) => set("premium_amount", e.target.value)} />
            <TextField select size="small" fullWidth required label="Premium frequency" value={v.premium_frequency}
              error={!!err("premium_frequency")} helperText={err("premium_frequency")}
              onChange={(e) => set("premium_frequency", e.target.value as PremiumFrequency)}>
              {PREMIUM_FREQUENCIES.map((f) => <MenuItem key={f.value} value={f.value}>{f.label}</MenuItem>)}
            </TextField>
          </Stack>
          <TextField size="small" label="Sum insured (₹, optional)" value={v.sum_insured} onChange={(e) => set("sum_insured", e.target.value)} />
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField size="small" fullWidth required type="date" label="Start date" value={v.start_date} slotProps={date}
              error={!!err("start_date")} helperText={err("start_date")} onChange={(e) => set("start_date", e.target.value)} />
            <TextField size="small" fullWidth required type="date" label="Expiry date" value={v.expiry_date} slotProps={date}
              error={!!err("expiry_date")} helperText={err("expiry_date")} onChange={(e) => set("expiry_date", e.target.value)} />
          </Stack>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField size="small" fullWidth type="date" label="Renewal date (optional)" value={v.renewal_date} slotProps={date}
              error={!!err("renewal_date")} helperText={err("renewal_date") ?? "Blank = the expiry date is used."}
              onChange={(e) => set("renewal_date", e.target.value)} />
            <TextField size="small" fullWidth required type="date" label="Policy issued on" value={v.policy_issued_on} slotProps={date}
              error={!!err("policy_issued_on")} helperText={err("policy_issued_on")} onChange={(e) => set("policy_issued_on", e.target.value)} />
          </Stack>
          <TextField size="small" label="Evidence reference (insurer mail, portal screenshot…)" value={v.evidence_ref}
            onChange={(e) => set("evidence_ref", e.target.value)} />
          <FormControlLabel control={<Checkbox checked={v.confirmed} onChange={(e) => set("confirmed", e.target.checked)} />}
            label="The purchase is confirmed and this policy has been issued." />
          {errors.confirmed && <Alert severity="warning">{errors.confirmed}</Alert>}
          {duplicate && (
            <Alert severity="warning" action={<Button size="small" onClick={() => { setConfirmDuplicate(true); }}>Use anyway</Button>}>
              A client with this mobile number already exists. Review it, then confirm to continue.
            </Alert>
          )}
          <ApiErrorAlert error={convert.error} />
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={convert.isPending}>Convert to client</Button>
      </DialogActions>
    </Dialog>
  );
}
