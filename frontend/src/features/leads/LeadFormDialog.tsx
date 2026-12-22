import { Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { LEAD_SOURCES, PERM, type LeadDetail, type SelectableLeadSourceCode } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useAuth } from "../../app/AuthProvider";
import { DuplicateWarning, duplicatesFrom } from "./duplicates";
import { LEAD_SOURCE_LABEL } from "./labels";
import { useCreateLead, useUpdateLead } from "./queries";

const fieldError = (e: unknown, name: string) => (e instanceof ApiError ? e.fields?.[name]?.join(" ") : undefined);

/** Create (lead undefined) or edit. The source is chosen once at creation and never edited. */
export function LeadFormDialog({ lead, onClose, onSaved }: { lead?: LeadDetail; onClose: () => void; onSaved: (l: LeadDetail) => void }) {
  const { hasPerm } = useAuth();
  const create = useCreateLead();
  const update = useUpdateLead(lead?.id ?? 0);
  const mut = lead ? update : create;
  const [v, setV] = useState({
    name: lead?.name ?? "", organization_name: lead?.organization_name ?? "", phone: lead?.phone ?? "", email: lead?.email ?? "", city: lead?.city ?? "",
    product_interest: lead?.product_interest ?? "", marketing_remarks: lead?.marketing_remarks ?? "",
    source: "" as SelectableLeadSourceCode | "", source_detail: "", reason: "", override_reason: "",
  });
  const set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement>) => setV({ ...v, [k]: e.target.value });
  const dups = duplicatesFrom(mut.error);
  const canOverride = hasPerm(PERM.overrideDuplicate);

  const submit = () => {
    const base = { name: v.name, organization_name: v.organization_name, phone: v.phone, email: v.email, city: v.city, product_interest: v.product_interest, marketing_remarks: v.marketing_remarks };
    const override = v.override_reason.trim() ? { override_reason: v.override_reason } : {};
    if (lead) update.mutate({ ...base, ...override, version: lead.version, reason: v.reason }, { onSuccess: onSaved });
    else create.mutate({ ...base, ...override, source: v.source as SelectableLeadSourceCode, source_detail: v.source_detail }, { onSuccess: onSaved });
  };
  const text = (k: keyof typeof v, label: string, extra: object = {}) => (
    <TextField size="small" label={label} value={v[k]} onChange={set(k)} error={!!fieldError(mut.error, k)} helperText={fieldError(mut.error, k)} {...extra} />
  );
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{lead ? `Edit ${lead.ref}` : "New lead"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {text("name", "Name", { required: true })}
          {text("organization_name", "Organization name", { required: !lead || !!lead.organization_name })}
          {text("phone", "Phone", { required: true })}
          {text("email", "Email")}
          {text("city", "City")}
          {text("product_interest", "Product interest")}
          {text("marketing_remarks", "Marketing remarks", { multiline: true, minRows: 2 })}
          {!lead && (
            <>
              <TextField select size="small" required label="Source" value={v.source} onChange={set("source")}
                error={!!fieldError(mut.error, "source")} helperText={fieldError(mut.error, "source") ?? "Chosen once; it cannot be changed later."}>
                {LEAD_SOURCES.map((s) => (
                <MenuItem key={s.code} value={s.code}>
                {LEAD_SOURCE_LABEL[s.code]}
                </MenuItem>
                ))}
              </TextField>
              {text("source_detail", "Source detail (campaign, referrer, …)")}
            </>
          )}
          {lead && text("reason", "Reason for this change", { required: true })}
          {dups && <DuplicateWarning duplicates={dups} />}
          {dups && canOverride && text("override_reason", "Reason to continue despite the duplicate")}
          {!dups && <ApiErrorAlert error={mut.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={mut.isPending}>{lead ? "Save changes" : "Create lead"}</Button>
      </DialogActions>
    </Dialog>
  );
}
