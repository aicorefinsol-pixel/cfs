import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { clientsApi, myLeadsApi } from "../../api/endpoints";
import type { ConvertInput, ConvertResult } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";

/** The assigned RM converts a lead into a client (Client ID CFS-00001...). Duplicate mobile or
 * PAN is refused with a generic message; Admin can approve a one-time mobile override. */
export function ConvertLeadDialog({ leadId, onClose }: { leadId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const prefill = useQuery({ queryKey: ["convert-prefill", leadId], queryFn: () => myLeadsApi.convertPrefill(leadId) });
  const types = useQuery({ queryKey: ["client-choices", "CLIENT_TYPE"], queryFn: () => clientsApi.choices("CLIENT_TYPE") });
  const potential = useQuery({ queryKey: ["client-choices", "POTENTIAL"], queryFn: () => clientsApi.choices("POTENTIAL") });
  const [form, setForm] = useState<ConvertInput>({ version: 0, name: "", mobile: "" });
  const [result, setResult] = useState<ConvertResult | null>(null);
  useEffect(() => {
    if (prefill.data) setForm((f) => ({ ...f, version: prefill.data.version, name: prefill.data.name, mobile: prefill.data.mobile, email: prefill.data.email, city: prefill.data.city }));
  }, [prefill.data]);
  const convert = useMutation({
    mutationFn: () => myLeadsApi.convert(leadId, form),
    onSuccess: async (r) => { setResult(r); await qc.invalidateQueries({ queryKey: ["my-leads"] }); },
  });
  const fieldError = (name: string) => convert.error instanceof ApiError ? convert.error.fields?.[name]?.join(" ") : undefined;
  const set = (key: keyof ConvertInput) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="convert-title">
      <DialogTitle id="convert-title">Convert to client</DialogTitle>
      <DialogContent>
        {result ? (
          <Alert severity="success" role="status">
            Client <strong>{result.client_code}</strong> ({result.name}) created on <DateTimeText value={result.converted_at} />,
            assigned to {result.assigned_rm_name}.
          </Alert>
        ) : (
          <Stack spacing={2} sx={{ pt: 1 }}>
            {prefill.isError && <ApiErrorAlert error={prefill.error} />}
            <Typography variant="body2" color="text.secondary">Name and mobile are required. PAN is checked for its format and must be unique.</Typography>
            <TextField label="Client name" required value={form.name} onChange={set("name")} error={!!fieldError("name")} helperText={fieldError("name")} />
            <TextField label="Mobile" required value={form.mobile} onChange={set("mobile")} error={!!fieldError("mobile")} helperText={fieldError("mobile")} />
            <TextField label="Email" value={form.email ?? ""} onChange={set("email")} error={!!fieldError("email")} helperText={fieldError("email")} />
            <TextField label="PAN" value={form.pan ?? ""} onChange={set("pan")} error={!!fieldError("pan")} helperText={fieldError("pan") ?? "Optional, e.g. ABCDE1234F"} />
            <TextField label="City" value={form.city ?? ""} onChange={set("city")} />
            <TextField select label="Client type" value={form.client_type ?? ""} onChange={set("client_type")}>
              <MenuItem value="">Not set</MenuItem>
              {(types.data ?? []).map((c) => <MenuItem key={c.code} value={c.code}>{c.label}</MenuItem>)}
            </TextField>
            <TextField select label="Potential" value={form.potential ?? ""} onChange={set("potential")}>
              <MenuItem value="">Not set</MenuItem>
              {(potential.data ?? []).map((c) => <MenuItem key={c.code} value={c.code}>{c.label}</MenuItem>)}
            </TextField>
            <TextField label="Conversion remark" multiline value={form.remark ?? ""} onChange={set("remark")} />
            {convert.error && <ApiErrorAlert error={convert.error} />}
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        {result ? (
          <Button variant="contained" onClick={() => navigate(`/clients/${result.id}`)}>Open client</Button>
        ) : (
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button variant="contained" disabled={!prefill.data || !form.name.trim() || !form.mobile.trim() || convert.isPending}
              onClick={() => convert.mutate()}>Convert</Button>
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
