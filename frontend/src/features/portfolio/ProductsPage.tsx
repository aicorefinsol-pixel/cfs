/** Portfolio Product Master (Phase 1, Admin). Shown only when the SERVER says this person may
 * manage it (the access endpoint: an Admin who is not a Boss holder, baseline flag on). Identity
 * fields (code, type, category, provider, plan, option) never change after creation; name and
 * exit-load disclosure change with a reason; is_active changes only by deactivate / reactivate,
 * each with a reason. Every change is audited by the database. The server enforces everything. */
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, List, ListItem, ListItemText, MenuItem, Skeleton, Stack,
  TextField, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { optionListsApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import type { PortfolioProduct, ProductEvent } from "./productsApi";
import {
  useCreateProduct, useDeactivateProduct, useProductAccess, useProductHistory, useProducts, useReactivateProduct, useUpdateProduct,
} from "./queries";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);
const ACTION_LABEL: Record<string, string> = {
  CREATED: "Created", UPDATED: "Updated", DEACTIVATED: "Deactivated", REACTIVATED: "Reactivated",
};

type DialogState =
  | { kind: "create" }
  | { kind: "edit" | "deactivate" | "reactivate" | "history"; row: PortfolioProduct }
  | null;

function changes(event: ProductEvent): string[] {
  const old = event.snapshot_old ?? {};
  return Object.entries(event.snapshot_new)
    .filter(([key, value]) => event.snapshot_old !== null && old[key] !== value)
    .map(([key, value]) => `${key}: ${String(old[key])} → ${String(value)}`);
}

function CreateDialog({ onClose }: { onClose: () => void }) {
  const categories = useQuery({ queryKey: ["option-lists", "categories"], queryFn: optionListsApi.categories });
  const create = useCreateProduct();
  const [form, setForm] = useState({
    code: "", name: "", product_type: "", category: "", provider: "", plan: "", option: "", exit_load_disclosure: "", reason: "",
  });
  const setField = (key: keyof typeof form, value: string) => setForm({ ...form, [key]: value });
  const ready = form.code && form.name && form.product_type && form.category && form.provider && form.reason.trim();
  const submit = () => create.mutate({ ...form, category: Number(form.category) }, { onSuccess: onClose });
  const text = (key: keyof typeof form, label: string, extra: object = {}) => (
    <TextField label={label} value={form[key]} onChange={(e) => setField(key, e.target.value)} size="small"
      error={!!fieldErr(create.error, key)} helperText={fieldErr(create.error, key)} {...extra} />
  );
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="product-create-title">
      <DialogTitle id="product-create-title">New product</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Alert severity="info">
          Code, product type, category, provider, plan and option cannot be changed after the product is created.
        </Alert>
        {text("code", "Code", { required: true, helperText: fieldErr(create.error, "code") ?? "Capital letters, digits and underscores (3 to 30)" })}
        {text("name", "Name", { required: true })}
        {text("product_type", "Product type", { required: true, helperText: fieldErr(create.error, "product_type") ?? "A display classification only; it never authorizes switching" })}
        <TextField select required size="small" label="Category" value={form.category} onChange={(e) => setField("category", e.target.value)}
          error={!!fieldErr(create.error, "category")} helperText={fieldErr(create.error, "category")}>
          {/* D-09: only ACTIVE categories can be chosen for a new product */}
          {(categories.data ?? []).filter((c) => c.is_active).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
        </TextField>
        {text("provider", "Provider", { required: true })}
        {text("plan", "Plan")}
        {text("option", "Option")}
        {text("exit_load_disclosure", "Exit-load disclosure", { multiline: true, minRows: 2 })}
        {text("reason", "Reason for this entry", { required: true, multiline: true, minRows: 2 })}
        <ApiErrorAlert error={create.error} />
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!ready || create.isPending} onClick={submit}>Create product</Button>
      </DialogActions>
    </Dialog>
  );
}

function EditDialog({ row, onClose }: { row: PortfolioProduct; onClose: () => void }) {
  const update = useUpdateProduct();
  const [name, setName] = useState(row.name);
  const [disclosure, setDisclosure] = useState(row.exit_load_disclosure);
  const [reason, setReason] = useState("");
  const changed = name !== row.name || disclosure !== row.exit_load_disclosure;
  const submit = () => update.mutate({
    id: row.id, version: row.version, reason,
    ...(name !== row.name ? { name } : {}),
    ...(disclosure !== row.exit_load_disclosure ? { exit_load_disclosure: disclosure } : {}),
  }, { onSuccess: onClose });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="product-edit-title">
      <DialogTitle id="product-edit-title">Edit {row.code}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography variant="body2" color="text.secondary">
          {row.product_type} · {row.category_name} · {row.provider}{row.plan && ` · ${row.plan}`}{row.option && ` · ${row.option}`}.
          These identity fields cannot be changed; to correct one, create a new product and deactivate this one.
        </Typography>
        <TextField label="Name" size="small" value={name} onChange={(e) => setName(e.target.value)}
          error={!!fieldErr(update.error, "name")} helperText={fieldErr(update.error, "name")} />
        <TextField label="Exit-load disclosure" size="small" multiline minRows={2} value={disclosure} onChange={(e) => setDisclosure(e.target.value)}
          error={!!fieldErr(update.error, "exit_load_disclosure")} helperText={fieldErr(update.error, "exit_load_disclosure")} />
        <TextField label="Reason for this change" required size="small" multiline minRows={2} value={reason} onChange={(e) => setReason(e.target.value)}
          error={!!fieldErr(update.error, "reason")} helperText={fieldErr(update.error, "reason")} />
        <ApiErrorAlert error={update.error} />
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!changed || !reason.trim() || update.isPending} onClick={submit}>Save change</Button>
      </DialogActions>
    </Dialog>
  );
}

function StatusDialog({ row, kind, onClose }: { row: PortfolioProduct; kind: "deactivate" | "reactivate"; onClose: () => void }) {
  const deactivate = useDeactivateProduct();
  const reactivate = useReactivateProduct();
  const run = kind === "deactivate" ? deactivate : reactivate;
  const [reason, setReason] = useState("");
  const title = kind === "deactivate" ? `Deactivate ${row.code}` : `Reactivate ${row.code}`;
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="product-status-title">
      <DialogTitle id="product-status-title">{title}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography variant="body2">
          {kind === "deactivate"
            ? "An inactive product cannot be chosen in new proposals. Holdings, history and instructions are never deleted."
            : "The product can be chosen in new proposals again."}
        </Typography>
        <TextField label="Reason for this change" required size="small" multiline minRows={2} value={reason} onChange={(e) => setReason(e.target.value)}
          error={!!fieldErr(run.error, "reason")} helperText={fieldErr(run.error, "reason")} />
        <ApiErrorAlert error={run.error} />
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color={kind === "deactivate" ? "warning" : "primary"} disabled={!reason.trim() || run.isPending}
          onClick={() => run.mutate({ id: row.id, version: row.version, reason }, { onSuccess: onClose })}>
          {kind === "deactivate" ? "Deactivate" : "Reactivate"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function HistoryDialog({ row, onClose }: { row: PortfolioProduct; onClose: () => void }) {
  const history = useProductHistory(row.id);
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="product-history-title">
      <DialogTitle id="product-history-title">History of {row.code}</DialogTitle>
      <DialogContent>
        <ApiErrorAlert error={history.error} />
        {history.isLoading && <Skeleton variant="rounded" height={64} aria-label="Loading history" />}
        <List aria-label="Product history" dense>
          {(history.data ?? []).map((e) => (
            <ListItem key={e.id} disableGutters>
              <ListItemText
                primary={`${ACTION_LABEL[e.action] ?? e.action} · version ${e.version}`}
                secondary={<>
                  <DateTimeText value={e.created_at} />{e.actor_name && ` · ${e.actor_name}`} · {e.reason}
                  {changes(e).map((c) => <span key={c} style={{ display: "block" }}>{c}</span>)}
                </>} />
            </ListItem>
          ))}
        </List>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

export function ProductsPage() {
  const access = useProductAccess();
  const [page, setPage] = useState(0);
  const [q, setQ] = useState("");
  const [active, setActive] = useState<"" | "1" | "0">("");
  const [dialog, setDialog] = useState<DialogState>(null);
  const allowed = access.data?.can_manage === true;
  const products = useProducts({ page: page + 1, q: q || undefined, active: active || undefined }, allowed);

  if (access.isLoading) return <Skeleton variant="rounded" height={96} aria-label="Loading access" />;
  if (!allowed) return <Alert severity="info">The Product Master is not available to you.</Alert>;

  const columns: Column<PortfolioProduct>[] = [
    { key: "code", header: "Code", render: (r) => r.code },
    { key: "name", header: "Name", render: (r) => r.name },
    { key: "type", header: "Type", render: (r) => r.product_type },
    { key: "category", header: "Category", render: (r) => r.category_name },
    { key: "provider", header: "Provider", render: (r) => r.provider },
    { key: "variant", header: "Plan / option", render: (r) => [r.plan, r.option].filter(Boolean).join(" / ") || "—" },
    { key: "status", header: "Status", render: (r) => <Chip size="small" color={r.is_active ? "success" : "default"} label={r.is_active ? "Active" : "Inactive"} /> },
    { key: "actions", header: "", render: (r) => (
      <Stack direction="row" spacing={0.5}>
        <Button size="small" onClick={() => setDialog({ kind: "edit", row: r })}>Edit</Button>
        <Button size="small" onClick={() => setDialog({ kind: r.is_active ? "deactivate" : "reactivate", row: r })}>
          {r.is_active ? "Deactivate" : "Reactivate"}
        </Button>
        <Button size="small" onClick={() => setDialog({ kind: "history", row: r })}>History</Button>
      </Stack>
    ) },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Administration · Portfolio" title="Portfolio products"
        subtitle="The product master used by portfolio changes. Identity fields never change after creation; every change needs a reason and is recorded in the product's history." />
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ alignItems: { sm: "center" } }}>
        <TextField size="small" label="Search code or name" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
        <TextField select size="small" label="Status" value={active} onChange={(e) => { setActive(e.target.value as "" | "1" | "0"); setPage(0); }} sx={{ minWidth: 140 }}>
          <MenuItem value="">All</MenuItem>
          <MenuItem value="1">Active</MenuItem>
          <MenuItem value="0">Inactive</MenuItem>
        </TextField>
        <Button variant="contained" onClick={() => setDialog({ kind: "create" })}>New product</Button>
      </Stack>
      <ApiErrorAlert error={products.error} />
      <DataTable caption="Portfolio products" columns={columns} rows={products.data?.results ?? []} getRowId={(r) => r.id}
        loading={products.isFetching} total={products.data?.count ?? 0} page={page} onPageChange={setPage}
        emptyMessage="No products match." />
      {dialog?.kind === "create" && <CreateDialog onClose={() => setDialog(null)} />}
      {dialog?.kind === "edit" && <EditDialog row={dialog.row} onClose={() => setDialog(null)} />}
      {(dialog?.kind === "deactivate" || dialog?.kind === "reactivate") && <StatusDialog row={dialog.row} kind={dialog.kind} onClose={() => setDialog(null)} />}
      {dialog?.kind === "history" && <HistoryDialog row={dialog.row} onClose={() => setDialog(null)} />}
    </Stack>
  );
}
