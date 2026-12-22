/** THE one form that creates a business lead (Insurance, Loan, SIP, Lumpsum). Used by the Business Leads
 * page and by an RM's client profile ("Submit business"). The creator becomes the permanent source on
 * the server; nothing here sets or changes the source. From a client profile the client's id is sent and
 * the server fills name and mobile from the client and refuses any client that is not the caller's. */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { serverFieldError, unplacedFieldErrors } from "../insurance/clientPolicyLabels";
import { sourcingApi, type SourcingProduct } from "../sourcing/sourcingApi";
import { leadHubApi } from "./leadHubApi";

const PRODUCTS: { value: SourcingProduct; label: string }[] = [
  { value: "INSURANCE", label: "Insurance" }, { value: "LOAN", label: "Loan" },
  { value: "SIP", label: "SIP" }, { value: "LUMPSUM", label: "Lumpsum" },
];
const FIELDS = ["product", "name", "mobile", "details", "estimated_value", "insurance_type", "insurance_type_details",
  "assigned_rm", "existing_client", "loan_need", "documents_held"] as const;
type Field = (typeof FIELDS)[number];

export interface LeadClientPrefill { id: number; name: string; mobile: string; rmId?: number | null }

export function CreateLeadDialog({ onClose, client, onCreated }: {
  onClose: () => void; client?: LeadClientPrefill; onCreated?: (leadId: number) => void;
}) {
  const qc = useQueryClient();
  const { user } = useAuth();
  const [v, setV] = useState({
    product: "" as SourcingProduct | "", name: client?.name ?? "", mobile: client?.mobile ?? "", details: "", estimated_value: "",
    insurance_type: "", insurance_type_details: "", assigned_rm: "", loan_need: "", documents_held: "",
  });
  const [unlink, setUnlink] = useState(false);
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({});
  const isInsurance = v.product === "INSURANCE";
  const needsRm = v.product === "SIP" || v.product === "LUMPSUM";
  const isLoan = v.product === "LOAN";
  const types = useQuery({ queryKey: ["sourcing", "insurance-types"], queryFn: sourcingApi.insuranceTypes, staleTime: 60_000, enabled: isInsurance });
  const rms = useQuery({ queryKey: ["leadhub", "rm-options"], queryFn: leadHubApi.rmOptions, staleTime: 60_000, enabled: needsRm || isLoan });
  const digits = v.mobile.replace(/\D/g, "").slice(-10);
  const match = useQuery({
    queryKey: ["leadhub", "client-match", digits], queryFn: () => leadHubApi.clientMatch(digits), staleTime: 60_000,
    enabled: !client && digits.length === 10,
  });
  const linked = !client && !unlink ? match.data?.match ?? null : null; // an existing CFS client with exactly this mobile
  const chosen = (types.data?.insurance_types ?? []).find((t) => String(t.id) === v.insurance_type);
  const rmList = rms.data ?? [];
  // an RM who is raising the lead defaults to themself as the responsible RM; they may pick another
  const inList = (id?: number | null) => id != null && rmList.some((r) => r.id === id);
  const clientRm = client?.rmId ?? linked?.rm?.id; // the client's responsible RM, when there is a linked client
  const ownRm = inList(clientRm) ? String(clientRm) : user?.employee_id != null && inList(user.employee_id) ? String(user.employee_id) : "";
  const rmValue = v.assigned_rm || (needsRm || isLoan ? ownRm : "");

  const m = useMutation({
    mutationFn: sourcingApi.submit,
    onSuccess: (row) => {
      void qc.invalidateQueries({ queryKey: ["leadhub"] });
      void qc.invalidateQueries({ queryKey: ["sourcing"] });
      onCreated?.(row.id);
      onClose();
    },
  });
  const set = (f: keyof typeof v, value: string) => {
    setV((p) => ({ ...p, [f]: value }));
    if (f in errors) setErrors((p) => ({ ...p, [f as Field]: undefined }));
  };
  const err = (f: Field) => errors[f] ?? serverFieldError(m.error, f);
  const extra = unplacedFieldErrors(m.error, FIELDS);

  const submit = () => {
    const found: typeof errors = {};
    if (!v.product) found.product = "Choose the product.";
    if (!v.name.trim()) found.name = "Enter the client's name.";
    if (v.mobile.replace(/\D/g, "").length < 10) found.mobile = "Enter a 10-digit mobile number.";
    if (isInsurance && !v.insurance_type) found.insurance_type = "Choose the insurance type.";
    if (isInsurance && chosen?.requires_details && !v.insurance_type_details.trim()) found.insurance_type_details = `Describe it: "${chosen.label}" needs details.`;
    if (needsRm && !rmValue) found.assigned_rm = "Select the Relationship Manager who will contact this client first.";
    setErrors(found);
    if (Object.keys(found).length) return;
    m.mutate({
      product: v.product as SourcingProduct, name: v.name.trim(), mobile: v.mobile.trim(), details: v.details.trim(),
      estimated_value: v.estimated_value.trim() || null,
      ...(client ? { existing_client: client.id } : linked ? { existing_client: linked.id } : {}),
      ...(isInsurance ? { insurance_type: Number(v.insurance_type), insurance_type_details: v.insurance_type_details.trim() } : {}),
      ...(needsRm || isLoan ? { assigned_rm: rmValue ? Number(rmValue) : null } : {}),
      ...(isLoan ? { loan_need: v.loan_need.trim(), documents_held: v.documents_held.split("\n").map((x) => x.trim()).filter(Boolean) } : {}),
    });
  };
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="lead-create">
      <DialogTitle id="lead-create">Create new lead</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {user?.employee_id == null && user?.roles?.includes("Admin") ? (
            <Alert severity="info">
              You are creating this lead as an Admin. It has no source employee, so nobody earns sourcing credit. It goes straight to
              the team that works it, the processing employee is scored as usual, and you follow it under Sent by me or All pipeline.
              Choose the Relationship Manager yourself wherever one is needed.
            </Alert>
          ) : (
            <Alert severity="info">
              You stay the permanent source of this lead. It goes straight to the team that works it (Insurance, Loan, or the RM you
              choose for SIP and Lumpsum) and you follow it under Sent by me. Credit is given only when the business is verified complete.
            </Alert>
          )}
          {client && <Alert severity="success">Client {client.name} is linked. Name and mobile come from the client profile.</Alert>}
          <TextField select size="small" required label="Product" value={v.product} error={!!err("product")} helperText={err("product")}
            onChange={(e) => set("product", e.target.value)}>
            {PRODUCTS.map((p) => <MenuItem key={p.value} value={p.value}>{p.label}</MenuItem>)}
          </TextField>
          {isInsurance && (
            <>
              <TextField select size="small" required label="Insurance type" value={v.insurance_type} disabled={types.isLoading}
                error={!!err("insurance_type")} helperText={err("insurance_type")} onChange={(e) => set("insurance_type", e.target.value)}>
                {(types.data?.insurance_types ?? []).map((t) => <MenuItem key={t.id} value={String(t.id)}>{t.label}</MenuItem>)}
              </TextField>
              {types.isError && <ApiErrorAlert error={types.error} />}
              {chosen?.requires_details && (
                <TextField size="small" required label="Insurance type details" value={v.insurance_type_details}
                  error={!!err("insurance_type_details")} helperText={err("insurance_type_details")}
                  onChange={(e) => set("insurance_type_details", e.target.value)} />
              )}
            </>
          )}
          {(needsRm || isLoan) && (
            <TextField select size="small" required={needsRm} label={needsRm ? "Relationship Manager" : "Referring Relationship Manager (optional)"}
              value={rmValue} disabled={rms.isLoading} error={!!err("assigned_rm")}
              helperText={err("assigned_rm") ?? (needsRm ? "This RM makes the first contact within 2 hours." : "Leave empty if no RM is involved.")}
              onChange={(e) => set("assigned_rm", e.target.value)}>
              {isLoan && <MenuItem value="">None</MenuItem>}
              {rmList.map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.full_name}{r.department ? ` (${r.department})` : ""}</MenuItem>)}
            </TextField>
          )}
          {rms.isError && <ApiErrorAlert error={rms.error} />}
          <TextField size="small" required label="Client name" value={v.name} disabled={!!client} error={!!err("name")} helperText={err("name")}
            onChange={(e) => set("name", e.target.value)} />
          <TextField size="small" required label="Mobile" value={v.mobile} disabled={!!client} error={!!err("mobile")} helperText={err("mobile")}
            onChange={(e) => set("mobile", e.target.value)} />
          {linked && (
            <Alert severity="info" action={<Button color="inherit" size="small" onClick={() => setUnlink(true)}>Do not link</Button>}>
              This mobile number belongs to existing CFS client {linked.name}
              {linked.rm ? ` (responsible RM: ${linked.rm.full_name})` : ""}. The lead will be linked to that client; you remain the source.
            </Alert>
          )}
          {isLoan && (
            <>
              <TextField size="small" label="Loan need" multiline minRows={2} value={v.loan_need} error={!!err("loan_need")} helperText={err("loan_need")}
                onChange={(e) => set("loan_need", e.target.value)} />
              <TextField size="small" label="Documents already held" multiline minRows={2} value={v.documents_held}
                helperText={err("documents_held") ?? "One per line"} error={!!err("documents_held")} onChange={(e) => set("documents_held", e.target.value)} />
            </>
          )}
          <TextField size="small" label="Estimated business value (₹, optional)" value={v.estimated_value} error={!!err("estimated_value")}
            helperText={err("estimated_value")} onChange={(e) => set("estimated_value", e.target.value)} />
          <TextField size="small" label="Details" multiline minRows={2} value={v.details} error={!!err("details")} helperText={err("details")}
            onChange={(e) => set("details", e.target.value)} />
          {extra.length > 0 && <Alert severity="error" role="alert">{extra.join(" ")}</Alert>}
          {!extra.length && !FIELDS.some((f) => serverFieldError(m.error, f)) && <ApiErrorAlert error={m.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={m.isPending}>Create lead</Button>
      </DialogActions>
    </Dialog>
  );
}
