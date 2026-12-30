/** New policy with its first term. Client, insurer and insurance type cannot be changed later
 * (approved decision D-C), so the dialog says so before saving. */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Stack, TextField,
} from "@mui/material";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { premiumLooksValid } from "./labels";
import { useInsuranceOptions } from "./queries";
import { ResponsibleEmployeeField, useCanChooseResponsible, withoutResponsible } from "./ResponsibleEmployeeField";
import type { InsuranceClient, InsurancePolicyDetail, InsurancePolicyInput, PremiumFrequency } from "./clientPolicyApi";
import {
  PREMIUM_FREQUENCIES, isIsoDate, policyNumberError, portalUrlError, serverFieldError, unplacedFieldErrors,
} from "./clientPolicyLabels";
import { useCreateInsurancePolicy, useInsuranceClients, useInsuranceCompanies } from "./clientPolicyQueries";
import { useDebounced } from "./ClientPolicyShared";

export interface TermValues {
  policy_number: string;
  premium_amount: string;
  premium_frequency: PremiumFrequency | "";
  sum_insured: string;
  start_date: string;
  expiry_date: string;
  /** Optional separate renewal date; blank = the renewal workflow follows the expiry date. */
  renewal_date?: string;
}

export interface PolicyFormValues extends TermValues {
  client: string;
  company: string;
  insurance_type: string;
  insurance_type_details: string;
  responsible_employee: string;
  portal_name: string;
  portal_url: string;
}

type Field = keyof PolicyFormValues;
type Errors = Partial<Record<Field, string>>;
const FIELDS: readonly Field[] = [
  "client", "company", "insurance_type", "insurance_type_details", "policy_number", "premium_amount", "premium_frequency",
  "sum_insured", "start_date", "expiry_date", "renewal_date", "responsible_employee", "portal_name", "portal_url",
];

/** Term checks shared by the new-policy and renewal forms (the server repeats each). */
export function validateTerm(v: TermValues, { numberRequired }: { numberRequired: boolean }): Partial<Record<keyof TermValues, string>> {
  const errors: Partial<Record<keyof TermValues, string>> = {};
  const number = policyNumberError(v.policy_number, numberRequired);
  if (number) errors.policy_number = number;
  if (!v.premium_amount.trim()) errors.premium_amount = "Enter the annual total premium.";
  else if (!premiumLooksValid(v.premium_amount)) errors.premium_amount = "Enter an amount in rupees, for example 24000 or 24,000.50.";
  if (!v.premium_frequency) errors.premium_frequency = "Choose how often the premium is paid.";
  if (v.sum_insured.trim() && !premiumLooksValid(v.sum_insured)) errors.sum_insured = "Enter an amount in rupees, for example 5,00,000.";
  if (!isIsoDate(v.start_date)) errors.start_date = "Enter the start date.";
  if (!isIsoDate(v.expiry_date)) errors.expiry_date = "Enter the expiry date.";
  if (!errors.start_date && !errors.expiry_date && v.expiry_date < v.start_date) {
    errors.expiry_date = "The expiry date cannot be before the start date.";
  }
  if (v.renewal_date && !isIsoDate(v.renewal_date)) errors.renewal_date = "Enter a valid renewal date.";
  else if (v.renewal_date && !errors.start_date && v.renewal_date < v.start_date) {
    errors.renewal_date = "The renewal date cannot be before the start date.";
  }
  return errors;
}

/** Requirement 3: "Other" (an option that requires details) needs the custom type. */
export function customTypeError(details: string, requiresDetails: boolean | undefined): string | null {
  const text = details.trim();
  if (requiresDetails && !text) return "Enter the custom insurance type.";
  if (text.length > 200) return "At most 200 characters.";
  return null;
}

export function validatePolicy(v: PolicyFormValues, typeRequiresDetails?: boolean): Errors {
  const errors: Errors = validateTerm(v, { numberRequired: true });
  if (!v.client) errors.client = "Choose the client.";
  if (!v.company) errors.company = "Choose the insurance company.";
  if (!v.insurance_type) errors.insurance_type = "Choose the insurance type.";
  const custom = customTypeError(v.insurance_type_details, typeRequiresDetails);
  if (v.insurance_type && custom) errors.insurance_type_details = custom;
  if (v.portal_name.trim().length > 120) errors.portal_name = "At most 120 characters.";
  const url = portalUrlError(v.portal_url);
  if (url) errors.portal_url = url;
  return errors;
}

export function toPolicyInput(v: PolicyFormValues, typeRequiresDetails?: boolean): InsurancePolicyInput {
  return {
    client: Number(v.client),
    company: Number(v.company),
    insurance_type: Number(v.insurance_type),
    insurance_type_details: typeRequiresDetails ? v.insurance_type_details.trim() : "",
    policy_number: v.policy_number.trim(),
    premium_amount: v.premium_amount.trim(),
    premium_frequency: v.premium_frequency as PremiumFrequency,
    sum_insured: v.sum_insured.trim() || null,
    start_date: v.start_date,
    expiry_date: v.expiry_date,
    renewal_date: v.renewal_date || null,
    responsible_employee: v.responsible_employee ? Number(v.responsible_employee) : null,
    portal_name: v.portal_name.trim(),
    portal_url: v.portal_url.trim(),
  };
}

/** Annual total premium, frequency, optional sum insured and the term dates. */
export function TermFields<T extends TermValues>({ v, set, errorFor, numberLabel, numberHelper, numberRequired, startDateHelper }: {
  v: T; set: (f: keyof TermValues, value: string) => void; errorFor: (f: keyof TermValues) => string | undefined;
  numberLabel: string; numberHelper?: string; numberRequired: boolean; startDateHelper?: string;
}) {
  // Use an explicit ISO text date instead of the browser-locale-dependent native date input.
  // This prevents DD/MM/YYYY vs MM/DD/YYYY ambiguity when creating or renewing a policy.
  const isoDateInput = {
    inputLabel: { shrink: true },
    htmlInput: { placeholder: "YYYY-MM-DD", inputMode: "numeric" as const, pattern: "\\d{4}-\\d{2}-\\d{2}" },
  };
  return (
    <>
      <TextField size="small" label={numberLabel} required={numberRequired} value={v.policy_number} error={!!errorFor("policy_number")}
        helperText={errorFor("policy_number") ?? numberHelper} onChange={(e) => set("policy_number", e.target.value)} />
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField size="small" fullWidth required label="Annual total premium (₹)" value={v.premium_amount}
          error={!!errorFor("premium_amount")} helperText={errorFor("premium_amount") ?? "Total for the year, whatever the frequency."}
          slotProps={{ htmlInput: { inputMode: "decimal" } }} onChange={(e) => set("premium_amount", e.target.value)} />
        <TextField select size="small" fullWidth required label="Premium frequency" value={v.premium_frequency}
          error={!!errorFor("premium_frequency")} helperText={errorFor("premium_frequency")}
          onChange={(e) => set("premium_frequency", e.target.value)}>
          {PREMIUM_FREQUENCIES.map((f) => <MenuItem key={f.value} value={f.value}>{f.label}</MenuItem>)}
        </TextField>
      </Stack>
      <TextField size="small" label="Sum insured (₹)" value={v.sum_insured} error={!!errorFor("sum_insured")}
        helperText={errorFor("sum_insured") ?? "Optional."} slotProps={{ htmlInput: { inputMode: "decimal" } }}
        onChange={(e) => set("sum_insured", e.target.value)} />
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField size="small" fullWidth required label="Start date (YYYY-MM-DD)" value={v.start_date} slotProps={isoDateInput}
          error={!!errorFor("start_date")}
          helperText={errorFor("start_date") ?? startDateHelper ?? "Use YYYY-MM-DD, for example 2021-06-01."}
          onChange={(e) => set("start_date", e.target.value)} />
        <TextField size="small" fullWidth required label="Expiry date (YYYY-MM-DD)" value={v.expiry_date} slotProps={isoDateInput}
          error={!!errorFor("expiry_date")}
          helperText={errorFor("expiry_date") ?? "Use YYYY-MM-DD, for example 2022-05-31."}
          onChange={(e) => set("expiry_date", e.target.value)} />
      </Stack>
      <TextField size="small" label="Renewal date (YYYY-MM-DD, optional)" value={v.renewal_date ?? ""} slotProps={isoDateInput}
        error={!!errorFor("renewal_date")}
        helperText={errorFor("renewal_date") ?? "Use YYYY-MM-DD. Drives renewal reminders and the Renewal Sheet. Blank = the expiry date is used."}
        onChange={(e) => set("renewal_date", e.target.value)} />
    </>
  );
}

export function PolicyFormDialog({ client, onClose, onSaved }: {
  client?: InsuranceClient; onClose: () => void; onSaved: (p: InsurancePolicyDetail) => void;
}) {
  const options = useInsuranceOptions();
  const canChoose = useCanChooseResponsible();
  const companies = useInsuranceCompanies(true);
  const create = useCreateInsurancePolicy();
  const [clientSearch, setClientSearch] = useState("");
  const search = useDebounced(clientSearch.trim());
  const clients = useInsuranceClients({ active: true, q: search || undefined, page: 1 }, !client);
  const [v, setV] = useState<PolicyFormValues>({
    client: client ? String(client.id) : "", company: "", insurance_type: "", insurance_type_details: "", policy_number: "",
    premium_amount: "", premium_frequency: "", sum_insured: "", start_date: "", expiry_date: "",
    responsible_employee: client?.responsible_employee ? String(client.responsible_employee.id) : "",
    portal_name: "", portal_url: "",
  });
  const [errors, setErrors] = useState<Errors>({});
  const errorFor = (f: Field) => errors[f] ?? serverFieldError(create.error, f);
  const typeOption = (options.data?.insurance_types ?? []).find((o) => String(o.id) === v.insurance_type);
  const extra = unplacedFieldErrors(create.error, FIELDS);
  const numberTaken = create.error instanceof ApiError && create.error.code === "policy_number_in_use";

  const set = (f: Field, value: string) => {
    setV((prev) => ({ ...prev, [f]: value }));
    if (errors[f]) setErrors((prev) => ({ ...prev, [f]: undefined }));
  };

  const submit = () => {
    const found = validatePolicy(v, typeOption?.requires_details);
    setErrors(found);
    if (Object.keys(found).length) return;
    create.mutate(withoutResponsible(toPolicyInput(v, typeOption?.requires_details), canChoose), { onSuccess: onSaved });
  };

  const clientRows = clients.data?.results ?? [];
  const select = (f: Field, label: string, rows: { id: number; label: string }[], loading: boolean, helper?: string) => (
    <TextField select size="small" required label={label} value={v[f]} disabled={loading}
      error={!!errorFor(f)} helperText={errorFor(f) ?? helper} onChange={(e) => set(f, e.target.value)}>
      {rows.length === 0 && <MenuItem value="" disabled>{loading ? "Loading…" : "Nothing to choose"}</MenuItem>}
      {rows.map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.label}</MenuItem>)}
    </TextField>
  );

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="policy-form-title">
      <DialogTitle id="policy-form-title">{client ? `New policy for ${client.name}` : "New policy"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {(options.isError || companies.isError) && <ApiErrorAlert error={options.error ?? companies.error} />}
          {!client && (
            <>
              <TextField size="small" label="Find client (name or mobile)" value={clientSearch}
                onChange={(e) => setClientSearch(e.target.value)} />
              {select("client", "Client", clientRows.map((c) => ({ id: c.id, label: `${c.name} · ${c.mobile}` })), clients.isLoading,
                "Only active clients are listed.")}
            </>
          )}
          {/* 4 Nov 2026: the company (insurer) is stored on this policy only; each policy of the
              same client can have its own company, even for the same insurance type. */}
          {select("company", "Insurance company (insurer)", (companies.data ?? []).map((c) => ({ id: c.id, label: c.name })), companies.isLoading,
            "Stored on this policy only. Company not listed? Add it under Insurers.")}
          {!companies.isLoading && !companies.isError && (companies.data ?? []).length === 0 && (
            <Alert severity="warning">
              No active insurance company yet. <Link component={RouterLink} to="/insurance/insurers">Add one under Insurers</Link>, then create the policy.
            </Alert>
          )}
          {select("insurance_type", "Insurance type", (options.data?.insurance_types ?? []).map((o) => ({ id: o.id, label: o.label })), options.isLoading)}
          {typeOption?.requires_details && (
            <TextField size="small" required label="Custom insurance type" value={v.insurance_type_details}
              error={!!errorFor("insurance_type_details")}
              helperText={errorFor("insurance_type_details") ?? `Describe the "${typeOption.label}" type, for example Marine cargo.`}
              onChange={(e) => set("insurance_type_details", e.target.value)} />
          )}
          <TermFields v={v} set={set} errorFor={errorFor} numberLabel="Policy number" numberRequired
            numberHelper="Letters, digits, spaces, '.', '/' and '-'. Spacing and punctuation are ignored when checking for duplicates." />
          <ResponsibleEmployeeField value={v.responsible_employee} onChange={(x) => set("responsible_employee", x)}
            error={errorFor("responsible_employee")} current={null} creating />
          <TextField size="small" label="Company name" value={v.portal_name} error={!!errorFor("portal_name")}
            helperText={errorFor("portal_name") ?? "Optional. Leave blank to use the insurer's company name."} onChange={(e) => set("portal_name", e.target.value)} />
          <TextField size="small" label="Company URL" value={v.portal_url} error={!!errorFor("portal_url")}
            helperText={errorFor("portal_url") ?? "Optional. https:// only. Never enter usernames or passwords."} onChange={(e) => set("portal_url", e.target.value)} />
          <Alert severity="info">Client, insurer and insurance type cannot be changed after the policy is saved.</Alert>
          {extra.length > 0 && <Alert severity="error" role="alert">{extra.join(" ")}</Alert>}
          {!numberTaken && !extra.length && !FIELDS.some((f) => serverFieldError(create.error, f)) && <ApiErrorAlert error={create.error} />}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={create.isPending}>Create policy</Button>
      </DialogActions>
    </Dialog>
  );
}
