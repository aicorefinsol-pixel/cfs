import { Alert, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { clientsApi } from "../../api/endpoints";
import { newRequestKey } from "../../api/requestKey";
import type { AcquisitionSource, ClientIntakeResult } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";

const SOURCES: { code: AcquisitionSource; label: string }[] = [
  { code: "SELF_GENERATED", label: "Self-generated" },
  { code: "REFERRAL", label: "Referral" },
  { code: "OTHER", label: "Other" },
];

const EMPTY = { name: "", mobile: "", email: "", city: "", acquisition_source: "" as AcquisitionSource | "", referral_name: "", remarks: "" };

/** The server did not say what happened (no response, a timeout or a server error). */
const isUnconfirmed = (error: unknown) => !!error && (!(error instanceof ApiError) || error.status >= 500);

/** An RM adds one new client of their own. The RM is always the signed-in user (the server takes
 * it from the session). One idempotency key per opened form, reused by every retry. */
export function AddClientDialog({ onClose, onAdded }: { onClose: () => void; onAdded: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [requestKey] = useState(newRequestKey);
  const [form, setForm] = useState(EMPTY);
  const [result, setResult] = useState<ClientIntakeResult | null>(null);
  const [closeWarning, setCloseWarning] = useState(false);
  const add = useMutation({
    mutationFn: () => clientsApi.intake({
      ...form,
      acquisition_source: form.acquisition_source as AcquisitionSource,
      referral_name: form.acquisition_source === "REFERRAL" ? form.referral_name : "",
      idempotency_key: requestKey,
    }),
    onSuccess: async (r) => {
      setResult(r);
      setCloseWarning(false);
      onAdded();
      await qc.invalidateQueries({ queryKey: ["clients"] });
    },
  });
  const unconfirmed = isUnconfirmed(add.error);
  // While the outcome is unknown the values are locked: a retry must send exactly the same request.
  const locked = add.isPending || unconfirmed;
  const fieldError = (name: string) => add.error instanceof ApiError ? add.error.fields?.[name]?.join(" ") : undefined;
  const set = (key: keyof typeof EMPTY) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  const field = (key: keyof typeof EMPTY, label: string, extra: { required?: boolean; multiline?: boolean; maxLength: number }) => (
    <TextField label={label} required={extra.required} multiline={extra.multiline} value={form[key]} onChange={set(key)} disabled={locked}
      inputProps={{ maxLength: extra.maxLength }} error={!!fieldError(key)} helperText={fieldError(key)} />
  );
  const requestClose = () => {
    if (!result && locked) setCloseWarning(true);
    else onClose();
  };
  const complete = !!form.name.trim() && !!form.mobile.trim() && !!form.acquisition_source;
  return (
    <Dialog open onClose={requestClose} fullWidth maxWidth="sm" aria-labelledby="add-client-title">
      <DialogTitle id="add-client-title">New client</DialogTitle>
      <DialogContent>
        {result ? (
          <Alert severity="success" role="status">
            Client <strong>{result.client_code}</strong> ({result.name}) was added to your client list.
          </Alert>
        ) : (
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Typography variant="body2" color="text.secondary">Full name, mobile and source are required. The client is assigned to you.</Typography>
            {field("name", "Full name", { required: true, maxLength: 150 })}
            {field("mobile", "Mobile", { required: true, maxLength: 32 })}
            {field("email", "Email", { maxLength: 254 })}
            {field("city", "City", { maxLength: 100 })}
            <TextField select required label="Source" value={form.acquisition_source} onChange={set("acquisition_source")} disabled={locked}
              error={!!fieldError("acquisition_source")} helperText={fieldError("acquisition_source")}>
              {SOURCES.map((s) => <MenuItem key={s.code} value={s.code}>{s.label}</MenuItem>)}
            </TextField>
            {form.acquisition_source === "REFERRAL" && field("referral_name", "Referral name", { maxLength: 150 })}
            {field("remarks", "Remarks", { multiline: true, maxLength: 2000 })}
            {unconfirmed && <Alert severity="warning">We couldn't confirm the result. Choose "Try again": it will not add the client twice.</Alert>}
            {add.error && !unconfirmed && <ApiErrorAlert error={add.error} />}
            {closeWarning && (
              <Alert severity="warning" action={<Button color="inherit" size="small" onClick={onClose}>Close anyway</Button>}>
                The client may still be saved. Check your client list before adding them again.
              </Alert>
            )}
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        {result ? (
          <>
            <Button onClick={onClose}>Close</Button>
            <Button variant="contained" onClick={() => navigate(`/clients/${result.id}`)}>Open client</Button>
          </>
        ) : (
          <>
            <Button onClick={requestClose}>Cancel</Button>
            <Button variant="contained" disabled={!complete || add.isPending} onClick={() => add.mutate()}
              startIcon={add.isPending ? <CircularProgress size={16} color="inherit" /> : undefined}>
              {unconfirmed ? "Try again" : "Add client"}
            </Button>
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
