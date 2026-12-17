/** C-08 / R-06 (round 2): Admin option lists - client types and potential (clients), product
 * categories and activity kinds (CRM). Codes are fixed once created. A product category's KPI
 * bucket and an activity kind's meeting / call flags decide which RM KPI a record counts for, so
 * the server refuses to change them once records use the option (409, shown as returned);
 * retiring an option hides it for NEW records only. Every change is audited by the server. */
import {
  Alert, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem,
  Paper, Stack, Tab, Table, TableBody, TableCell, TableHead, TableRow, Tabs, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { optionListsApi } from "../../api/endpoints";
import { PERM, type ActivityKind, type ClientChoice, type ProductCategory } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);
const KPI_BUCKETS = [
  ["SIP", "SIP (R01)"], ["LUMPSUM", "Lumpsum (R02)"], ["INSURANCE", "Insurance (R03)"], ["LOAN", "Loan (R04)"], ["NONE", "Not a KPI bucket"],
] as const;
const KINDS = [["CLIENT_TYPE", "Client type"], ["POTENTIAL", "Potential"]] as const;

type Editing =
  | { list: "choice"; row: ClientChoice | null }
  | { list: "category"; row: ProductCategory | null }
  | { list: "kind"; row: ActivityKind | null };

interface Form { kind: string; code: string; label: string; sort_order: string; is_active: boolean; kpi_bucket: string; is_meeting: boolean; is_call: boolean }
const EMPTY: Form = { kind: "CLIENT_TYPE", code: "", label: "", sort_order: "0", is_active: true, kpi_bucket: "NONE", is_meeting: false, is_call: false };

export function OptionListsPage() {
  const { hasPerm } = useAuth();
  const clientLists = hasPerm(PERM.manageClientOptions);
  const crmLists = hasPerm(PERM.manageCrmOptions);
  const tabs = [...(clientLists ? ["client"] : []), ...(crmLists ? ["categories", "kinds"] : [])];
  const [tab, setTab] = useState(0);
  const current = tabs[tab] ?? tabs[0];
  const qc = useQueryClient();
  const choices = useQuery({ queryKey: ["option-lists", "choices"], queryFn: optionListsApi.clientChoices, enabled: clientLists });
  const categories = useQuery({ queryKey: ["option-lists", "categories"], queryFn: optionListsApi.categories, enabled: crmLists });
  const kinds = useQuery({ queryKey: ["option-lists", "kinds"], queryFn: optionListsApi.activityKinds, enabled: crmLists });
  const [editing, setEditing] = useState<Editing | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);

  const open = (next: Editing) => {
    save.reset();
    const r = next.row;
    if (next.list === "choice") setForm({ ...EMPTY, ...(r ? { kind: (r as ClientChoice).kind, code: r.code, label: (r as ClientChoice).label, sort_order: String(r.sort_order), is_active: r.is_active } : {}) });
    if (next.list === "category") setForm({ ...EMPTY, ...(r ? { code: r.code, label: (r as ProductCategory).name, kpi_bucket: (r as ProductCategory).kpi_bucket, sort_order: String(r.sort_order), is_active: r.is_active } : {}) });
    if (next.list === "kind") setForm({ ...EMPTY, ...(r ? { code: r.code, label: (r as ActivityKind).name, is_meeting: (r as ActivityKind).is_meeting, is_call: (r as ActivityKind).is_call, sort_order: String(r.sort_order), is_active: r.is_active } : {}) });
    setEditing(next);
  };
  const save = useMutation({
    mutationFn: async () => {
      const e = editing!;
      const sort_order = Number(form.sort_order || 0);
      if (e.list === "choice") {
        return e.row
          ? optionListsApi.editClientChoice(e.row.id, { kind: e.row.kind, label: form.label, sort_order, is_active: form.is_active })
          : optionListsApi.addClientChoice({ kind: form.kind, code: form.code, label: form.label, sort_order });
      }
      if (e.list === "category") {
        const body = { name: form.label, kpi_bucket: form.kpi_bucket, sort_order, is_active: form.is_active };
        return e.row ? optionListsApi.editCategory(e.row.id, body) : optionListsApi.addCategory({ ...body, code: form.code });
      }
      const body = { name: form.label, is_meeting: form.is_meeting, is_call: form.is_call, sort_order, is_active: form.is_active };
      return e.row ? optionListsApi.editActivityKind(e.row.id, body) : optionListsApi.addActivityKind({ ...body, code: form.code });
    },
    onSuccess: async () => { setEditing(null); await qc.invalidateQueries({ queryKey: ["option-lists"] }); },
  });
  const status = (active: boolean) => <Chip size="small" color={active ? "success" : "default"} label={active ? "Active" : "Retired"} />;
  const title = editing ? `${editing.row ? "Edit" : "Add"} ${editing.list === "choice" ? "client option" : editing.list === "category" ? "product category" : "activity kind"}` : "";

  if (tabs.length === 0) return <Alert severity="info">You do not manage any option list.</Alert>;
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">Option lists</Typography>
        <Typography color="text.secondary">Codes never change once created. Retiring an option hides it for new records; existing records keep it.</Typography>
      </Box>
      <Tabs value={Math.max(0, tabs.indexOf(current))} onChange={(_, v) => setTab(v)} aria-label="Option lists">
        {tabs.map((t) => <Tab key={t} label={t === "client" ? "Client types & potential" : t === "categories" ? "Product categories" : "Activity kinds"} />)}
      </Tabs>
      {current === "client" && (
        <Paper sx={{ p: 2 }} component="section" aria-label="Client options">
          <Box sx={{ mb: 1 }}><Button variant="outlined" onClick={() => open({ list: "choice", row: null })}>Add client option</Button></Box>
          {choices.isError && <ApiErrorAlert error={choices.error} />}
          <Table size="small" aria-label="Client options table">
            <TableHead><TableRow><TableCell>List</TableCell><TableCell>Code</TableCell><TableCell>Label</TableCell><TableCell>Order</TableCell><TableCell>Status</TableCell><TableCell /></TableRow></TableHead>
            <TableBody>
              {(choices.data ?? []).map((c) => (
                <TableRow key={c.id}>
                  <TableCell>{c.kind === "CLIENT_TYPE" ? "Client type" : "Potential"}</TableCell><TableCell>{c.code}</TableCell>
                  <TableCell>{c.label}</TableCell><TableCell>{c.sort_order}</TableCell><TableCell>{status(c.is_active)}</TableCell>
                  <TableCell><Button size="small" aria-label={`Edit ${c.label}`} onClick={() => open({ list: "choice", row: c })}>Edit</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Paper>
      )}
      {current === "categories" && (
        <Paper sx={{ p: 2 }} component="section" aria-label="Product categories">
          <Box sx={{ mb: 1 }}><Button variant="outlined" onClick={() => open({ list: "category", row: null })}>Add product category</Button></Box>
          {categories.isError && <ApiErrorAlert error={categories.error} />}
          <Table size="small" aria-label="Product categories table">
            <TableHead><TableRow><TableCell>Code</TableCell><TableCell>Name</TableCell><TableCell>KPI bucket</TableCell><TableCell>Order</TableCell><TableCell>Status</TableCell><TableCell /></TableRow></TableHead>
            <TableBody>
              {(categories.data ?? []).map((c) => (
                <TableRow key={c.id}>
                  <TableCell>{c.code}</TableCell><TableCell>{c.name}</TableCell>
                  <TableCell>{KPI_BUCKETS.find(([v]) => v === c.kpi_bucket)?.[1] ?? c.kpi_bucket}</TableCell>
                  <TableCell>{c.sort_order}</TableCell><TableCell>{status(c.is_active)}</TableCell>
                  <TableCell><Button size="small" aria-label={`Edit ${c.name}`} onClick={() => open({ list: "category", row: c })}>Edit</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Paper>
      )}
      {current === "kinds" && (
        <Paper sx={{ p: 2 }} component="section" aria-label="Activity kinds">
          <Box sx={{ mb: 1 }}><Button variant="outlined" onClick={() => open({ list: "kind", row: null })}>Add activity kind</Button></Box>
          {kinds.isError && <ApiErrorAlert error={kinds.error} />}
          <Table size="small" aria-label="Activity kinds table">
            <TableHead><TableRow><TableCell>Code</TableCell><TableCell>Name</TableCell><TableCell>Counts as</TableCell><TableCell>Order</TableCell><TableCell>Status</TableCell><TableCell /></TableRow></TableHead>
            <TableBody>
              {(kinds.data ?? []).map((k) => (
                <TableRow key={k.id}>
                  <TableCell>{k.code}</TableCell><TableCell>{k.name}</TableCell>
                  <TableCell>{k.is_meeting ? "Meeting (R11)" : k.is_call ? "Call (R08)" : "Neither"}</TableCell>
                  <TableCell>{k.sort_order}</TableCell><TableCell>{status(k.is_active)}</TableCell>
                  <TableCell><Button size="small" aria-label={`Edit ${k.name}`} onClick={() => open({ list: "kind", row: k })}>Edit</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Paper>
      )}
      <Dialog open={!!editing} onClose={() => setEditing(null)} fullWidth maxWidth="sm" aria-labelledby="option-title">
        <DialogTitle id="option-title">{title}</DialogTitle>
        <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
          {editing?.list === "choice" && !editing.row && (
            <TextField select label="List" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              {KINDS.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
            </TextField>
          )}
          <TextField label="Code" value={form.code} disabled={!!editing?.row} required={!editing?.row}
            onChange={(e) => setForm({ ...form, code: e.target.value })} error={!!fieldErr(save.error, "code")}
            helperText={fieldErr(save.error, "code") ?? (editing?.row ? "The code never changes." : "Upper case; spaces become _.")} />
          <TextField label={editing?.list === "choice" ? "Label" : "Name"} required value={form.label}
            onChange={(e) => setForm({ ...form, label: e.target.value })}
            error={!!(fieldErr(save.error, "label") ?? fieldErr(save.error, "name"))} helperText={fieldErr(save.error, "label") ?? fieldErr(save.error, "name")} />
          {editing?.list === "category" && (
            <TextField select label="KPI bucket" value={form.kpi_bucket} onChange={(e) => setForm({ ...form, kpi_bucket: e.target.value })}
              error={!!fieldErr(save.error, "kpi_bucket")}
              helperText={fieldErr(save.error, "kpi_bucket") ?? "Decides which revenue KPI and incentive bucket verified business counts for. Fixed once transactions use the category."}>
              {KPI_BUCKETS.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
            </TextField>
          )}
          {editing?.list === "kind" && (
            <Stack>
              <FormControlLabel control={<Checkbox checked={form.is_meeting} onChange={(e) => setForm({ ...form, is_meeting: e.target.checked })} />} label="Counts as a meeting (R11)" />
              <FormControlLabel control={<Checkbox checked={form.is_call} onChange={(e) => setForm({ ...form, is_call: e.target.checked })} />} label="Counts as a call (R08)" />
              <Typography variant="caption" color="text.secondary">Fixed once activities use the kind. A kind cannot be both.</Typography>
            </Stack>
          )}
          <TextField label="Order" value={form.sort_order} inputProps={{ inputMode: "numeric" }} onChange={(e) => setForm({ ...form, sort_order: e.target.value })} />
          {editing?.row && (
            <FormControlLabel control={<Checkbox checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />} label="Active (offered for new records)" />
          )}
          <ApiErrorAlert error={save.error} />
        </Stack></DialogContent>
        <DialogActions>
          <Button onClick={() => setEditing(null)}>Cancel</Button>
          <Button variant="contained" disabled={!form.label.trim() || (!editing?.row && !form.code.trim()) || save.isPending || (form.is_meeting && form.is_call)}
            onClick={() => save.mutate()}>Save</Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
