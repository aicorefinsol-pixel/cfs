/** Create or edit an Insurance client. A matching name or mobile number is never a hard block:
 * the server returns the matches, and the save goes through only after the user confirms
 * (approved decisions 3 and D-E, on create and on edit). */
import {
  Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  Stack, TextField, Typography,
} from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { ResponsibleEmployeeField, useCanChooseResponsible, withoutResponsible } from "./ResponsibleEmployeeField";
import type { InsuranceClient, InsuranceClientInput, InsuranceClientUpdateInput } from "./clientPolicyApi";
import {
  clientDuplicatesFrom, emailError, isVersionConflict, mobileError, serverFieldError,
  unplacedFieldErrors,
} from "./clientPolicyLabels";
import { useCreateInsuranceClient, useReloadInsuranceClient, useUpdateInsuranceClient } from "./clientPolicyQueries";

export interface ClientFormValues {
  name: string;
  mobile: string;
  email: string;
  address: string;
  remarks: string;
  responsible_employee: string;
}
type Field = keyof ClientFormValues;
type Errors = Partial<Record<Field, string>>;
const FIELDS: readonly Field[] = ["name", "mobile", "email", "address", "remarks", "responsible_employee"];

export function validateClient(v: ClientFormValues): Errors {
  const errors: Errors = {};
  if (!v.name.trim()) errors.name = "Enter the client's name.";
  else if (v.name.trim().length > 150) errors.name = "At most 150 characters.";
  const mobile = mobileError(v.mobile);
  if (mobile) errors.mobile = mobile;
  const email = emailError(v.email);
  if (email) errors.email = email;
  if (v.address.trim().length > 2000) errors.address = "At most 2000 characters.";
  if (v.remarks.trim().length > 2000) errors.remarks = "At most 2000 characters.";
  return errors;
}

function initialValues(c?: InsuranceClient): ClientFormValues {
  return {
    name: c?.name ?? "", mobile: c?.mobile ?? "", email: c?.email ?? "", address: c?.address ?? "",
    remarks: c?.remarks ?? "", responsible_employee: c?.responsible_employee ? String(c.responsible_employee.id) : "",
  };
}

function toInput(v: ClientFormValues): InsuranceClientInput {
  return {
    name: v.name.trim(), mobile: v.mobile.trim(), email: v.email.trim(), address: v.address.trim(),
    remarks: v.remarks.trim(), responsible_employee: v.responsible_employee ? Number(v.responsible_employee) : null,
  };
}

/** Only the changed fields, plus the version the form was opened with. */
export function changedClientInput(before: ClientFormValues, after: ClientFormValues, version: number): InsuranceClientUpdateInput {
  const a = toInput(after);
  const b = toInput(before);
  const out: InsuranceClientUpdateInput = { version };
  for (const key of Object.keys(a) as (keyof InsuranceClientInput)[]) {
    if (a[key] !== b[key]) (out as unknown as Record<string, unknown>)[key] = a[key];
  }
  return out;
}

export function InsuranceClientFormDialog({ client, onClose, onSaved }: {
  client?: InsuranceClient; onClose: () => void; onSaved: (c: InsuranceClient) => void;
}) {
  const canChoose = useCanChooseResponsible();
  const create = useCreateInsuranceClient();
  const update = useUpdateInsuranceClient(client?.id ?? 0);
  const mutation = client ? update : create;
  const reload = useReloadInsuranceClient(client?.id ?? 0);
  const [initial] = useState(() => initialValues(client));
  const [v, setV] = useState<ClientFormValues>(initial);
  const [errors, setErrors] = useState<Errors>({});
  const [confirmDuplicate, setConfirmDuplicate] = useState(false);

  const duplicates = clientDuplicatesFrom(mutation.error);
  const conflict = isVersionConflict(mutation.error);
  const extra = unplacedFieldErrors(mutation.error, FIELDS);
  const errorFor = (f: Field) => errors[f] ?? serverFieldError(mutation.error, f);

  const change = (f: Field, value: string) => {
    setV({ ...v, [f]: value });
    if (errors[f]) setErrors({ ...errors, [f]: undefined });
    // A different name or mobile needs a fresh duplicate review and a fresh confirmation.
    if ((f === "name" || f === "mobile") && duplicates) {
      setConfirmDuplicate(false);
      mutation.reset();
    }
  };

  const submit = () => {
    const found = validateClient(v);
    setErrors(found);
    if (Object.keys(found).length) return;
    const confirm = duplicates && confirmDuplicate ? { confirm_duplicate: true } : {};
    if (client) {
      const input = changedClientInput(initial, v, client.version);
      if (Object.keys(input).length === 1) {
        setErrors({ name: "Nothing was changed." });
        return;
      }
      update.mutate({ ...input, ...confirm }, { onSuccess: onSaved });
    } else {
      create.mutate({ ...withoutResponsible(toInput(v), canChoose), ...confirm }, { onSuccess: onSaved });
    }
  };

  const text = (f: Field, label: string, props: { required?: boolean; helper?: string; multiline?: boolean; autoFocus?: boolean } = {}) => (
    <TextField size="small" label={label} value={v[f]} required={props.required} autoFocus={props.autoFocus}
      multiline={props.multiline} minRows={props.multiline ? 2 : undefined}
      error={!!errorFor(f)} helperText={errorFor(f) ?? props.helper}
      onChange={(e) => change(f, e.target.value)} />
  );

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="client-form-title">
      <DialogTitle id="client-form-title">{client ? `Edit ${client.name}` : "New insurance client"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {text("name", "Client name", { required: true, autoFocus: true })}
          {text("mobile", "Mobile", { required: true, helper: "For example 98765 43210 or +91 98765 43210." })}
          {text("email", "Email", { helper: "Optional." })}
          {text("address", "Address", { multiline: true, helper: "Optional." })}
          <ResponsibleEmployeeField value={v.responsible_employee} onChange={(x) => change("responsible_employee", x)}
            error={errorFor("responsible_employee")} current={client?.responsible_employee} creating={!client} />
          {text("remarks", "Remarks", { multiline: true, helper: "Optional." })}
          {duplicates && (
            <Alert severity="warning" role="alert">
              <Typography variant="body2" sx={{ mb: 1 }}>An Insurance client with the same name or mobile number already exists:</Typography>
              <ul style={{ margin: 0, paddingLeft: 20 }} aria-label="Possible duplicates">
                {duplicates.map((d) => (
                  <li key={d.id}>
                    {d.name}, {d.mobile}{d.is_active ? "" : " (inactive)"} (same {d.matched_on.join(" and ")})
                  </li>
                ))}
              </ul>
              <FormControlLabel sx={{ mt: 1 }}
                control={<Checkbox checked={confirmDuplicate} onChange={(e) => setConfirmDuplicate(e.target.checked)} />}
                label="I have checked: this is a different client. Save anyway." />
            </Alert>
          )}
          {conflict && (
            <Alert severity="warning" role="alert"
              action={<Button color="inherit" size="small" onClick={() => { reload(); onClose(); }}>Reload latest version</Button>}>
              This client was changed by someone else. Reload the latest version, then make your change again.
            </Alert>
          )}
          {extra.length > 0 && <Alert severity="error" role="alert">{extra.join(" ")}</Alert>}
          {!duplicates && !conflict && !extra.length && !FIELDS.some((f) => serverFieldError(mutation.error, f)) &&
            <ApiErrorAlert error={mutation.error} />}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit}
          disabled={mutation.isPending || conflict || (!!duplicates && !confirmDuplicate)}>
          {client ? "Save changes" : "Create client"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
