import {
  Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  MenuItem, Stack, TextField, Typography, type TextFieldProps,
} from "@mui/material";
import { useState, type ChangeEvent } from "react";

import { ApiError } from "../../api/apiClient";
import {
  PROSPECT_STATUSES, type DuplicateProspect, type InsuranceOption, type ProspectDetail,
  type ProspectInput, type ProspectStatus, type ProspectUpdateInput,
} from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { premiumLooksValid } from "./labels";
import { useCreateProspect, useInsuranceOptions, useReloadProspect, useUpdateProspect } from "./queries";
import { ResponsibleEmployeeField, useCanChooseResponsible, withoutResponsible } from "./ResponsibleEmployeeField";

interface FormValues {
  name: string;
  insurance_type: string;
  insurance_type_details: string;
  source_category: string;
  source_details: string;
  estimated_premium: string;
  initial_remarks: string;
  status: ProspectStatus;
  responsible_employee: string;
}
type Field = keyof FormValues;
type Errors = Partial<Record<Field, string>>;

const LIMITS: Partial<Record<Field, number>> = {
  name: 150, insurance_type_details: 200, source_details: 200, estimated_premium: 64, initial_remarks: 2000,
};

function initialValues(p?: ProspectDetail): FormValues {
  return {
    name: p?.name ?? "",
    insurance_type: p ? String(p.insurance_type.id) : "",
    insurance_type_details: p?.insurance_type_details ?? "",
    source_category: p ? String(p.source_category.id) : "",
    source_details: p?.source_details ?? "",
    estimated_premium: p ? (p.estimated_premium_input || p.estimated_premium || "") : "",
    initial_remarks: p?.initial_remarks ?? "",
    status: p?.status ?? "NEW",
    responsible_employee: p?.responsible_employee ? String(p.responsible_employee.id) : "",
  };
}

/** Options list plus the prospect's current (possibly since deactivated) value, so editing an old
 * prospect never silently changes it. */
function withCurrent(list: InsuranceOption[] | undefined, current?: InsuranceOption): InsuranceOption[] {
  const rows = list ?? [];
  return current && !rows.some((o) => o.id === current.id) ? [...rows, current] : rows;
}

export function validateProspect(v: FormValues, typeOption?: InsuranceOption, sourceOption?: InsuranceOption): Errors {
  const errors: Errors = {};
  if (!v.name.trim()) errors.name = "Enter the prospect's name.";
  if (!v.insurance_type) errors.insurance_type = "Choose an insurance type.";
  if (!v.source_category) errors.source_category = "Choose who sourced this prospect.";
  if (typeOption?.requires_details && !v.insurance_type_details.trim()) errors.insurance_type_details = `Describe it: "${typeOption.label}" needs details.`;
  if (sourceOption?.requires_details && !v.source_details.trim()) errors.source_details = `Describe it: "${sourceOption.label}" needs details.`;
  if (!premiumLooksValid(v.estimated_premium)) errors.estimated_premium = "Enter an amount in rupees, for example 25000 or 25,000.50.";
  for (const [field, max] of Object.entries(LIMITS) as [Field, number][]) {
    if (!errors[field] && v[field].trim().length > max) errors[field] = `At most ${max} characters.`;
  }
  return errors;
}

function duplicatesFrom(error: unknown): DuplicateProspect[] | null {
  if (!(error instanceof ApiError) || error.code !== "duplicate_prospect_found") return null;
  const rows = (error.fields as unknown as { duplicates?: DuplicateProspect[] }).duplicates;
  return Array.isArray(rows) ? rows : [];
}

function toInput(v: FormValues): ProspectInput {
  return {
    name: v.name.trim(),
    insurance_type: Number(v.insurance_type),
    insurance_type_details: v.insurance_type_details.trim(),
    source_category: Number(v.source_category),
    source_details: v.source_details.trim(),
    estimated_premium: v.estimated_premium.trim() || null,
    initial_remarks: v.initial_remarks.trim(),
    status: v.status,
    responsible_employee: v.responsible_employee ? Number(v.responsible_employee) : null,
  };
}

/** Only the fields that changed, plus the version the form was opened with. */
function changedInput(before: FormValues, after: FormValues, version: number): ProspectUpdateInput {
  const a = toInput(after);
  const b = toInput(before);
  const out: ProspectUpdateInput = { version };
  for (const key of Object.keys(a) as (keyof ProspectInput)[]) {
    if (a[key] !== b[key]) (out as unknown as Record<string, unknown>)[key] = a[key];
  }
  return out;
}

/** Create (prospect undefined) or edit. The serial number is assigned by the server. */
export function ProspectFormDialog({ prospect, onClose, onSaved }: {
  prospect?: ProspectDetail; onClose: () => void; onSaved: (p: ProspectDetail) => void;
}) {
  const options = useInsuranceOptions();
  const canChoose = useCanChooseResponsible();
  const create = useCreateProspect();
  const update = useUpdateProspect(prospect?.id ?? 0);
  const mutation = prospect ? update : create;
  const reload = useReloadProspect(prospect?.id ?? 0);
  const [initial] = useState(() => initialValues(prospect));
  const [v, setV] = useState<FormValues>(initial);
  const [errors, setErrors] = useState<Errors>({});
  const [confirmDuplicate, setConfirmDuplicate] = useState(false);

  const types = withCurrent(options.data?.insurance_types, prospect?.insurance_type);
  const sources = withCurrent(options.data?.source_categories, prospect?.source_category);
  const typeOption = types.find((o) => String(o.id) === v.insurance_type);
  const sourceOption = sources.find((o) => String(o.id) === v.source_category);
  const duplicates = duplicatesFrom(mutation.error);
  const conflict = mutation.error instanceof ApiError && mutation.error.code === "version_conflict";

  const serverError = (field: Field) => (mutation.error instanceof ApiError ? mutation.error.fields?.[field]?.join(" ") : undefined);
  const errorFor = (field: Field) => errors[field] ?? serverError(field);
  const set = (field: Field) => (e: ChangeEvent<HTMLInputElement>) => {
    setV({ ...v, [field]: e.target.value });
    if (errors[field]) setErrors({ ...errors, [field]: undefined });
  };

  const submit = () => {
    const found = validateProspect(v, typeOption, sourceOption);
    setErrors(found);
    if (Object.keys(found).length) return;
    const extra = duplicates && confirmDuplicate ? { confirm_duplicate: true } : {};
    if (prospect) update.mutate({ ...changedInput(initial, v, prospect.version), ...extra }, { onSuccess: onSaved });
    else create.mutate({ ...withoutResponsible(toInput(v), canChoose), ...extra }, { onSuccess: onSaved });
  };

  const text = (field: Field, label: string, props: Partial<TextFieldProps> = {}) => {
    const { helperText, ...rest } = props;
    return (
      <TextField size="small" label={label} value={v[field]} onChange={set(field)} error={!!errorFor(field)}
        {...rest} helperText={errorFor(field) ?? helperText} />
    );
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="prospect-form-title">
      <DialogTitle id="prospect-form-title">{prospect ? `Edit ${prospect.serial}` : "New insurance prospect"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {options.isError && <ApiErrorAlert error={options.error} />}
          {text("name", "Prospect name", { required: true, autoFocus: true })}
          <TextField select size="small" required label="Insurance type" value={v.insurance_type} onChange={set("insurance_type")}
            error={!!errorFor("insurance_type")} helperText={errorFor("insurance_type")} disabled={options.isLoading}>
            {types.map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.label}</MenuItem>)}
          </TextField>
          {(typeOption?.requires_details || v.insurance_type_details) &&
            text("insurance_type_details", "Insurance type details", { required: !!typeOption?.requires_details })}
          <TextField select size="small" required label="Sourced by" value={v.source_category} onChange={set("source_category")}
            error={!!errorFor("source_category")} helperText={errorFor("source_category")} disabled={options.isLoading}>
            {sources.map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.label}</MenuItem>)}
          </TextField>
          {text("source_details", "Source details", { required: !!sourceOption?.requires_details, helperText: "Referrer, campaign or other detail." })}
          {text("estimated_premium", "Estimated premium (₹)", { slotProps: { htmlInput: { inputMode: "decimal" } }, helperText: "Optional. For example 25000 or 25,000.50." })}
          <TextField select size="small" label="Status" value={v.status} onChange={set("status")}
            error={!!errorFor("status")} helperText={errorFor("status")}>
            {PROSPECT_STATUSES.map((s) => (
              <MenuItem key={s.code} value={s.code}>
                {s.label}
              </MenuItem>
            ))}
          </TextField>
          <ResponsibleEmployeeField value={v.responsible_employee} onChange={(x) => setV({ ...v, responsible_employee: x })}
            error={errorFor("responsible_employee")} current={prospect?.responsible_employee} creating={!prospect} />
          {text("initial_remarks", "Initial remarks", { multiline: true, minRows: 3 })}
          {duplicates && (
            <Alert severity="warning" role="alert">
              <Typography variant="body2" sx={{ mb: 1 }}>A prospect with this name and insurance type already exists:</Typography>
              <ul style={{ margin: 0, paddingLeft: 20 }}>
                {duplicates.map((d) => (
                  <li key={d.id}>
                    {d.serial}, {d.name}
                  </li>
                ))}
              </ul>
              <FormControlLabel sx={{ mt: 1 }} control={<Checkbox checked={confirmDuplicate} onChange={(e) => setConfirmDuplicate(e.target.checked)} />}
                label="I have checked: this is a different prospect. Save anyway." />
            </Alert>
          )}
          {conflict && (
            <Alert severity="warning" role="alert"
              action={<Button color="inherit" size="small" onClick={() => { reload(); onClose(); }}>Reload latest version</Button>}>
              This prospect was changed by someone else. Reload the latest version, then make your change again.
            </Alert>
          )}
          {!duplicates && !conflict && <ApiErrorAlert error={mutation.error} />}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={mutation.isPending || conflict || (!!duplicates && !confirmDuplicate)}>
          {prospect ? "Save changes" : "Create prospect"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
