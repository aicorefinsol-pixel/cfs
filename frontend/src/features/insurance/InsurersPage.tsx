/** Insurer master: name, the company name and the company's web address (stored in portal_name /
 * portal_url; labels renamed 4 Nov 2026, D3a-A, no schema change). Login usernames and passwords
 * are never stored (approved decision). Insurers are deactivated, never deleted. */
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Stack, TextField,
} from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import type { InsuranceCompany, InsuranceCompanyUpdateInput } from "./clientPolicyApi";
import { portalUrlError, serverFieldError, unplacedFieldErrors } from "./clientPolicyLabels";
import { useInsuranceCompanies, useSaveInsuranceCompany } from "./clientPolicyQueries";
import { ActiveChip, ConfirmDialog, SuccessNote } from "./ClientPolicyShared";

type Values = { name: string; portal_name: string; portal_url: string };
type Errors = Partial<Record<keyof Values, string>>;
const FIELDS = ["name", "portal_name", "portal_url"] as const;

export function validateInsurer(v: Values): Errors {
  const errors: Errors = {};
  if (!v.name.trim()) errors.name = "Enter the insurer's name.";
  else if (v.name.trim().length > 160) errors.name = "At most 160 characters.";
  if (v.portal_name.trim().length > 120) errors.portal_name = "At most 120 characters.";
  const url = portalUrlError(v.portal_url);
  if (url) errors.portal_url = url;
  return errors;
}

export function InsurerFormDialog({ insurer, onClose, onSaved }: {
  insurer?: InsuranceCompany; onClose: () => void; onSaved: (c: InsuranceCompany) => void;
}) {
  const save = useSaveInsuranceCompany(insurer?.id);
  const [initial] = useState<Values>(() => ({
    name: insurer?.name ?? "", portal_name: insurer?.portal_name ?? "", portal_url: insurer?.portal_url ?? "",
  }));
  const [v, setV] = useState<Values>(initial);
  const [errors, setErrors] = useState<Errors>({});
  const errorFor = (f: keyof Values) => errors[f] ?? serverFieldError(save.error, f);
  const extra = unplacedFieldErrors(save.error, FIELDS);

  const submit = () => {
    const found = validateInsurer(v);
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: InsuranceCompanyUpdateInput = {};
    for (const f of FIELDS) {
      if (!insurer || v[f].trim() !== initial[f].trim()) input[f] = v[f].trim();
    }
    if (insurer && Object.keys(input).length === 0) {
      setErrors({ name: "Nothing was changed." });
      return;
    }
    save.mutate(input, { onSuccess: onSaved });
  };

  const field = (f: keyof Values, label: string, helper?: string, required = false) => (
    <TextField size="small" label={label} required={required} value={v[f]} error={!!errorFor(f)}
      helperText={errorFor(f) ?? helper}
      onChange={(e) => { setV({ ...v, [f]: e.target.value }); if (errors[f]) setErrors({ ...errors, [f]: undefined }); }} />
  );

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="insurer-form-title">
      <DialogTitle id="insurer-form-title">{insurer ? `Edit ${insurer.name}` : "New insurer"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} component="form" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {field("name", "Insurer name", "Must be unique (case and spacing are ignored).", true)}
          {field("portal_name", "Company name", "Name as shown on the company's website (optional).")}
          {field("portal_url", "Company URL", "Optional. https:// only.")}
          <Alert severity="info">Never enter login usernames or passwords here. Only the company's name and web address are kept.</Alert>
          {extra.length > 0 && <Alert severity="error" role="alert">{extra.join(" ")}</Alert>}
          {!extra.length && !FIELDS.some((f) => serverFieldError(save.error, f)) && <ApiErrorAlert error={save.error} />}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={save.isPending}>{insurer ? "Save changes" : "Add insurer"}</Button>
      </DialogActions>
    </Dialog>
  );
}

export function InsurersPage() {
  const [filter, setFilter] = useState<"all" | "active" | "inactive">("all");
  const active = filter === "all" ? undefined : filter === "active";
  const companies = useInsuranceCompanies(active);
  const [editing, setEditing] = useState<InsuranceCompany | "new" | null>(null);
  const [toggling, setToggling] = useState<InsuranceCompany | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const toggle = useSaveInsuranceCompany(toggling?.id);
  const rows = companies.data ?? [];

  const columns: Column<InsuranceCompany>[] = [
    { key: "name", header: "Insurer", render: (c) => <strong>{c.name}</strong> },
    { key: "portal", header: "Company URL", render: (c) => c.portal_url
      ? <Link href={c.portal_url} target="_blank" rel="noopener noreferrer">{c.portal_name || c.portal_url}</Link>
      : (c.portal_name || "—") },
    { key: "status", header: "Status", render: (c) => <ActiveChip active={c.is_active} /> },
    { key: "actions", header: "", render: (c) => (
      <Stack direction="row" spacing={1}>
        <Button size="small" onClick={() => setEditing(c)} aria-label={`Edit ${c.name}`}>Edit</Button>
        <Button size="small" color={c.is_active ? "warning" : "primary"} onClick={() => { toggle.reset(); setToggling(c); }}
          aria-label={`${c.is_active ? "Deactivate" : "Reactivate"} ${c.name}`}>
          {c.is_active ? "Deactivate" : "Reactivate"}
        </Button>
      </Stack>
    ) },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Insurance" title="Insurers" subtitle="Insurance companies and their web addresses."
        actions={<Button variant="contained" onClick={() => setEditing("new")}>New insurer</Button>} />
      <SuccessNote message={done} onClose={() => setDone(null)} />
      <TextField select size="small" label="Show" value={filter} sx={{ maxWidth: 200 }}
        onChange={(e) => setFilter(e.target.value as typeof filter)}>
        <MenuItem value="all">All insurers</MenuItem>
        <MenuItem value="active">Active only</MenuItem>
        <MenuItem value="inactive">Inactive only</MenuItem>
      </TextField>
      {companies.isError && <ApiErrorAlert error={companies.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption="Insurers" columns={columns} rows={rows} getRowId={(c) => c.id}
          loading={companies.isLoading || companies.isFetching} total={rows.length} page={0} pageSize={Math.max(rows.length, 1)}
          onPageChange={() => undefined}
          emptyMessage={filter === "all" ? "No insurers yet. Add the first one with New insurer." : "No insurers match this filter."} />
      </Box>
      {editing && (
        <InsurerFormDialog insurer={editing === "new" ? undefined : editing} onClose={() => setEditing(null)}
          onSaved={(c) => { setEditing(null); setDone(`Saved ${c.name}.`); }} />
      )}
      {toggling && (
        <ConfirmDialog title={toggling.is_active ? `Deactivate ${toggling.name}?` : `Reactivate ${toggling.name}?`}
          confirmLabel={toggling.is_active ? "Deactivate" : "Reactivate"} danger={toggling.is_active}
          pending={toggle.isPending} error={toggle.error} onClose={() => setToggling(null)}
          onConfirm={() => toggle.mutate({ is_active: !toggling.is_active }, {
            onSuccess: (c) => { setToggling(null); setDone(`${c.name} is now ${c.is_active ? "active" : "inactive"}.`); },
          })}>
          {toggling.is_active
            ? "New policies cannot be added for an inactive insurer. Existing policies are not changed."
            : "The insurer can be chosen for new policies again."}
        </ConfirmDialog>
      )}
    </Stack>
  );
}
