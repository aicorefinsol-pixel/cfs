import { Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import { PERM, type OpportunityRow } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

/** RM opens a pipeline opportunity for one of their clients (from the client profile). R05 counts
 * WON opportunities against meetings; R06 counts OPEN ones with no follow-up for 7 days. */
export function NewOpportunityDialog({ clientId, onClose }: { clientId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const options = useQuery({ queryKey: ["crm-options"], queryFn: crmApi.options });
  const [form, setForm] = useState({ product_category: "", potential_value: "", expected_close: "", notes: "" });
  const save = useMutation({
    mutationFn: () => crmApi.createOpportunity({
      client: clientId, product_category: form.product_category, notes: form.notes,
      potential_value: form.potential_value.trim() || null, expected_close: form.expected_close || null,
    }),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["crm-opportunities"] }); onClose(); },
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>New opportunity</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <TextField select label="Product category" required value={form.product_category} onChange={set("product_category")}
          error={!!fieldErr(save.error, "product_category")} helperText={fieldErr(save.error, "product_category")}>
          {(options.data?.product_categories ?? []).map((c) => <MenuItem key={c.code} value={c.code}>{c.name}</MenuItem>)}
        </TextField>
        <TextField label="Potential value (₹, optional)" value={form.potential_value} onChange={set("potential_value")} inputProps={{ inputMode: "decimal" }}
          error={!!fieldErr(save.error, "potential_value")} helperText={fieldErr(save.error, "potential_value")} />
        <TextField type="date" label="Expected close (optional)" value={form.expected_close} onChange={set("expected_close")} slotProps={{ inputLabel: { shrink: true } }} />
        <TextField label="Notes" multiline value={form.notes} onChange={set("notes")} />
        <ApiErrorAlert error={save.error} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!form.product_category || save.isPending} onClick={() => save.mutate()}>Save</Button></DialogActions>
    </Dialog>
  );
}

/** The RM's own pipeline (Boss / Admin / MIS see every RM's, read-only). Closing records WON or LOST. */
export function PipelinePage() {
  const qc = useQueryClient();
  const { hasPerm } = useAuth();
  const worker = hasPerm(PERM.workOwnActivities);
  const [page, setPage] = useState(0);
  const [stage, setStage] = useState("OPEN");
  const [closing, setClosing] = useState<{ row: OpportunityRow; stage: "WON" | "LOST" } | null>(null);
  const [reason, setReason] = useState("");
  const list = useQuery({ queryKey: ["crm-opportunities", page, stage], queryFn: () => crmApi.opportunities({ page: page + 1, stage }) });
  const close = useMutation({
    mutationFn: () => crmApi.closeOpportunity(closing!.row.id, closing!.row.version, closing!.stage, reason),
    onSuccess: async () => { setClosing(null); setReason(""); await qc.invalidateQueries({ queryKey: ["crm-opportunities"] }); },
  });
  const columns: Column<OpportunityRow>[] = [
    { key: "who", header: "Client / lead", render: (o) => o.client_code ?? o.lead_ref ?? "—" },
    { key: "rm", header: "RM", render: (o) => o.rm_name },
    { key: "product", header: "Product", render: (o) => o.product_category_name },
    { key: "value", header: "Potential", render: (o) => (o.potential_value ? `₹${o.potential_value}` : "—") },
    { key: "close", header: "Expected close", render: (o) => o.expected_close ?? "—" },
    { key: "stage", header: "Stage", render: (o) => <>{o.stage}{o.close_reason && <Typography variant="caption" display="block">{o.close_reason}</Typography>}</> },
    { key: "last", header: "Last activity", render: (o) => (o.last_activity_at ? o.last_activity_at.slice(0, 10) : "—") },
    { key: "actions", header: "", render: (o) => (worker && o.stage === "OPEN" ? (
      <Stack direction="row" spacing={0.5}>
        <Button size="small" onClick={() => setClosing({ row: o, stage: "WON" })}>Won</Button>
        <Button size="small" color="warning" onClick={() => setClosing({ row: o, stage: "LOST" })}>Lost</Button>
      </Stack>) : null) },
  ];
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">RM Pipeline</Typography>
        <Typography color="text.secondary">Open a new opportunity from the client&apos;s profile. Log a follow-up activity at least every 7 days, or it counts as stale.</Typography>
      </Box>
      <TextField select size="small" label="Stage" value={stage} sx={{ maxWidth: 220 }} onChange={(e) => { setPage(0); setStage(e.target.value); }}>
        <MenuItem value="">All</MenuItem>
        {["OPEN", "WON", "LOST"].map((s) => <MenuItem key={s} value={s}>{s.toLowerCase()}</MenuItem>)}
      </TextField>
      {list.isError && <ApiErrorAlert error={list.error} />}
      <DataTable caption="Opportunities" columns={columns} rows={list.data?.results ?? []} getRowId={(o) => o.id}
        loading={list.isLoading} total={list.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="No opportunities." />
      <Dialog open={!!closing} onClose={() => setClosing(null)} fullWidth maxWidth="xs">
        <DialogTitle>{closing?.stage === "WON" ? "Mark as won" : "Mark as lost"}</DialogTitle>
        <DialogContent>
          <TextField fullWidth sx={{ mt: 1 }} label={closing?.stage === "LOST" ? "Reason (required)" : "Note (optional)"} value={reason} onChange={(e) => setReason(e.target.value)} />
          <ApiErrorAlert error={close.error} />
        </DialogContent>
        <DialogActions><Button onClick={() => setClosing(null)}>Back</Button>
          <Button variant="contained" disabled={close.isPending || (closing?.stage === "LOST" && !reason.trim())} onClick={() => close.mutate()}>Confirm</Button></DialogActions>
      </Dialog>
    </Stack>
  );
}
