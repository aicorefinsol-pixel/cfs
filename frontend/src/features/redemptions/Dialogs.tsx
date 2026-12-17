import {
  Alert, Autocomplete, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { clientsApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import type { CreateRequestInput, RecordInput, RedemptionAccess } from "./api";
import { PRODUCT_LABEL, PRODUCTS, SOURCE_LABEL } from "./labels";
import { useCreateRequest, useRecordExecution } from "./queries";

export interface Field {
  name: string; label: string; required?: boolean; multiline?: boolean; helper?: string; minLength?: number;
  initial?: string; type?: "text" | "date";
}

const fieldError = (error: unknown, name: string) => (error instanceof ApiError ? error.fields?.[name]?.join(" ") : undefined);
const EXCEPTION = ["exception_reason", "exception_reference"];

/** Errors that belong to no field on the form (403, 409, ...) are shown above it. */
function formLevel(error: unknown, names: string[]): unknown {
  if (!(error instanceof ApiError)) return error;
  return names.some((n) => error.fields?.[n]) ? null : error;
}

/** One small form in a dialog: client checks mirror the service's required/minimum rules, the
 * server decides everything else and its field errors appear next to the field. When the server
 * says the same person holds two roles it asks for the reason and evidence, shown here. */
export function ActionDialog({ title, intro, fields, submitLabel, open, pending, error, onClose, onSubmit, onReload, tone }: {
  title: string; intro?: string; fields: Field[]; submitLabel: string; open: boolean; pending: boolean; error: unknown;
  onClose: () => void; onSubmit: (values: Record<string, string>) => void; onReload?: () => void; tone?: "error";
}) {
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [f.name, f.initial ?? ""])));
  const [checked, setChecked] = useState(false);
  const needsException = error instanceof ApiError && (error.code === "exception_required" || EXCEPTION.some((n) => error.fields?.[n]));
  const shown: Field[] = needsException ? [...fields, { name: "exception_reason", label: "Reason for acting in two roles", required: true, multiline: true, minLength: 10 },
    { name: "exception_reference", label: "Evidence reference", required: true }] : fields;
  const localError = (f: Field): string | undefined => {
    const v = (values[f.name] ?? "").trim();
    if (f.required && !v) return `${f.label} is required.`;
    if (f.minLength && v && v.length < f.minLength) return `${f.label} must have at least ${f.minLength} characters.`;
    return undefined;
  };
  const submit = () => {
    setChecked(true);
    if (shown.some(localError)) return;
    onSubmit(Object.fromEntries(Object.entries(values).map(([k, v]) => [k, v.trim()])));
  };
  const conflict = error instanceof ApiError && error.status === 409;
  return (
    <Dialog open={open} onClose={pending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="redemption-dialog-title">
      <DialogTitle id="redemption-dialog-title">{title}</DialogTitle>
      <DialogContent>
        <Stack component="form" aria-label={title} spacing={1.5} sx={{ pt: 1 }} noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {intro && <Alert severity="info">{intro}</Alert>}
          <ApiErrorAlert error={formLevel(error, shown.map((f) => f.name))} />
          {conflict && onReload && <div><Button size="small" onClick={onReload}>Reload the latest version</Button></div>}
          {shown.map((f) => {
            const message = (checked ? localError(f) : undefined) ?? fieldError(error, f.name);
            return (
              <TextField key={f.name} label={f.label} required={f.required} multiline={f.multiline} minRows={f.multiline ? 2 : undefined}
                type={f.type === "date" ? "date" : "text"} slotProps={f.type === "date" ? { inputLabel: { shrink: true } } : undefined}
                value={values[f.name] ?? ""} onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
                error={!!message} helperText={message ?? f.helper} size="small" />
            );
          })}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={pending}>Cancel</Button>
        <Button variant="contained" color={tone} disabled={pending} onClick={submit}>{submitLabel}</Button>
      </DialogActions>
    </Dialog>
  );
}

function ClientPicker({ value, onChange, error }: { value: number | null; onChange: (id: number | null) => void; error?: string }) {
  const [text, setText] = useState("");
  const clients = useQuery({ queryKey: ["redemptions", "client-choices", text], queryFn: () => clientsApi.list({ q: text || undefined, kyc_status: "COMPLETED", is_active: "true" }) });
  const options = clients.data?.results ?? [];
  return (
    <Autocomplete size="small" options={options} loading={clients.isFetching} filterOptions={(o) => o}
      getOptionLabel={(c) => `${c.client_code} · ${c.name}`} isOptionEqualToValue={(a, b) => a.id === b.id}
      value={options.find((c) => c.id === value) ?? null} onChange={(_, c) => onChange(c?.id ?? null)}
      onInputChange={(_, v, reason) => { if (reason === "input") setText(v); }}
      renderInput={(params) => <TextField {...params} label="Client" required error={!!error} helperText={error ?? "Active clients with completed KYC."} />} />
  );
}

/** A new request. An RM sees only their own clients (server-side); Operations may also record a
 * request for the client or an already executed redemption (prior authorization required). */
export function CreateRequestDialog({ access, open, onClose, onCreated, initialClient }: {
  access: RedemptionAccess; open: boolean; onClose: () => void; onCreated: (id: number) => void; initialClient?: number | null;
}) {
  const create = useCreateRequest();
  const [client, setClient] = useState<number | null>(initialClient ?? null);
  const [form, setForm] = useState({ product_category: "", requested_amount: "", request_date: "", note: "", source: "OPS_ON_BEHALF", prior_auth_ref: "", prior_auth_date: "" });
  const [checked, setChecked] = useState(false);
  const executed = access.can_handle && form.source === "OPS_RECORDED_EXECUTED";
  const set = (name: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [name]: e.target.value }));
  const err = (name: string, local?: string) => (checked ? local : undefined) ?? fieldError(create.error, name);
  const names = ["client", "product_category", "requested_amount", "request_date", "note", "source", "prior_auth_ref", "prior_auth_date"];
  const send = () => {
    setChecked(true);
    if (!client || !form.product_category || !form.requested_amount.trim() || (executed && (!form.prior_auth_ref.trim() || !form.prior_auth_date))) return;
    const input: CreateRequestInput = {
      client, product_category: form.product_category, requested_amount: form.requested_amount.trim(),
      request_date: form.request_date || null, note: form.note.trim(),
      ...(access.can_handle ? { source: form.source } : {}),
      ...(executed ? { prior_auth_ref: form.prior_auth_ref.trim(), prior_auth_date: form.prior_auth_date } : {}),
    };
    create.mutateAsync(input).then((row) => onCreated(row.id), () => undefined);
  };
  return (
    <Dialog open={open} onClose={create.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="new-redemption-title">
      <DialogTitle id="new-redemption-title">New redemption request</DialogTitle>
      <DialogContent>
        <Stack component="form" aria-label="New redemption request" spacing={1.5} sx={{ pt: 1 }} noValidate onSubmit={(e) => { e.preventDefault(); send(); }}>
          <Alert severity="info">The request goes to Operations for approval. Nothing is deducted from the client&apos;s portfolio.</Alert>
          <ApiErrorAlert error={formLevel(create.error, names)} />
          <ClientPicker value={client} onChange={setClient} error={err("client", client ? undefined : "Choose a client.")} />
          <TextField select size="small" label="Product" required value={form.product_category} onChange={set("product_category")}
            error={!!err("product_category", form.product_category ? undefined : "Choose a product.")}
            helperText={err("product_category", form.product_category ? undefined : "Choose a product.")}>
            {PRODUCTS.map((p) => <MenuItem key={p} value={p}>{PRODUCT_LABEL[p]}</MenuItem>)}
          </TextField>
          <TextField size="small" label="Requested amount (₹)" required value={form.requested_amount} onChange={set("requested_amount")}
            error={!!err("requested_amount", form.requested_amount.trim() ? undefined : "Requested amount is required.")}
            helperText={err("requested_amount", form.requested_amount.trim() ? undefined : "Requested amount is required.") ?? "Rupees, at most 2 decimals."} />
          <TextField size="small" type="date" label="Request date" value={form.request_date} onChange={set("request_date")}
            slotProps={{ inputLabel: { shrink: true } }} error={!!err("request_date")} helperText={err("request_date") ?? "Leave empty for today."} />
          <TextField size="small" label="Note" value={form.note} onChange={set("note")} error={!!err("note")} helperText={err("note")} />
          {access.can_handle && (
            <TextField select size="small" label="How the request arrived" value={form.source} onChange={set("source")} error={!!err("source")} helperText={err("source")}>
              {(["OPS_ON_BEHALF", "OPS_RECORDED_EXECUTED"] as const).map((s) => <MenuItem key={s} value={s}>{SOURCE_LABEL[s]}</MenuItem>)}
            </TextField>
          )}
          {executed && (
            <>
              <TextField size="small" label="Prior authorization reference" required value={form.prior_auth_ref} onChange={set("prior_auth_ref")}
                error={!!err("prior_auth_ref", form.prior_auth_ref.trim() ? undefined : "The prior authorization reference is required.")}
                helperText={err("prior_auth_ref", form.prior_auth_ref.trim() ? undefined : "The prior authorization reference is required.")} />
              <TextField size="small" type="date" label="Prior authorization date" required value={form.prior_auth_date} onChange={set("prior_auth_date")}
                slotProps={{ inputLabel: { shrink: true } }} error={!!err("prior_auth_date", form.prior_auth_date ? undefined : "The prior authorization date is required.")}
                helperText={err("prior_auth_date", form.prior_auth_date ? undefined : "The prior authorization date is required.")} />
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={create.isPending}>Cancel</Button>
        <Button variant="contained" disabled={create.isPending} onClick={send}>Submit request</Button>
      </DialogActions>
    </Dialog>
  );
}

/** Record one (partial) execution of an approved request (Operations only; the server decides). */
export function RecordExecutionDialog({ requestId, remaining, open, onClose }: {
  requestId: number; remaining: string | null; open: boolean; onClose: () => void;
}) {
  const record = useRecordExecution(requestId);
  const [fields, setFields] = useState<RecordInput>({ amount: "", execution_date: "", reference: "", evidence_note: "" });
  const [checked, setChecked] = useState(false);
  const set = (name: keyof RecordInput) => (e: { target: { value: string } }) => setFields((f) => ({ ...f, [name]: e.target.value }));
  const required = (name: "amount" | "execution_date" | "reference", label: string) => (checked && !fields[name].trim() ? `${label} is required.` : undefined) ?? fieldError(record.error, name);
  const send = () => {
    setChecked(true);
    if (!fields.amount.trim() || !fields.execution_date || !fields.reference.trim()) return;
    record.mutateAsync({ ...fields, amount: fields.amount.trim(), reference: fields.reference.trim(), evidence_note: fields.evidence_note?.trim() }).then(onClose, () => undefined);
  };
  return (
    <Dialog open={open} onClose={record.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="record-execution-title">
      <DialogTitle id="record-execution-title">Record an execution</DialogTitle>
      <DialogContent>
        <Stack component="form" aria-label="Record an execution" spacing={1.5} sx={{ pt: 1 }} noValidate onSubmit={(e) => { e.preventDefault(); send(); }}>
          <Alert severity="info">
            Record a redemption that was carried out outside CFS. It becomes outflow only after another person verifies it.
            {remaining !== null && ` Remaining to execute: ₹${Number(remaining).toLocaleString("en-IN")}.`}
          </Alert>
          <ApiErrorAlert error={formLevel(record.error, ["amount", "execution_date", "reference", "evidence_note"])} />
          <TextField size="small" label="Amount (₹)" required value={fields.amount} onChange={set("amount")} error={!!required("amount", "Amount")} helperText={required("amount", "Amount")} />
          <TextField size="small" type="date" label="Execution date" required value={fields.execution_date} onChange={set("execution_date")}
            slotProps={{ inputLabel: { shrink: true } }} error={!!required("execution_date", "Execution date")} helperText={required("execution_date", "Execution date")} />
          <TextField size="small" label="Reference" required value={fields.reference} onChange={set("reference")} error={!!required("reference", "Reference")}
            helperText={required("reference", "Reference") ?? "The bank / RTA / platform reference. Each reference can be used once."} />
          <TextField size="small" label="Evidence note" value={fields.evidence_note} onChange={set("evidence_note")} error={!!fieldError(record.error, "evidence_note")} helperText={fieldError(record.error, "evidence_note")} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={record.isPending}>Cancel</Button>
        <Button variant="contained" disabled={record.isPending} onClick={send}>Record execution</Button>
      </DialogActions>
    </Dialog>
  );
}
