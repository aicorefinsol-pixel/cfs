/** Package 8: the RM's portfolio updates after a redemption (list). The server scopes the list
 * (the responsible RM; managers and view-all roles read through their existing access) and owns the
 * reminder clock: this screen shows its stage, overdue flag and next follow-up as given. */
import { Alert, Box, Button, Checkbox, FormControlLabel, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import { StatusChip, type StatusTone } from "../../components/StatusChip";
import { day } from "./parts";
import { inr } from "./labels";
import type { PortfolioUpdate } from "./portfolioApi";
import { usePortfolioUpdates } from "./portfolioQueries";
import { moduleOff } from "./queries";

export const OBLIGATION_STATUS_LABEL: Record<string, string> = {
  OPEN: "Open", UNABLE: "Unable to assess", RESOLVED: "Resolved", CANCELLED: "Cancelled",
};
const TONE: Record<string, StatusTone> = { OPEN: "warning", UNABLE: "info", RESOLVED: "success", CANCELLED: "neutral" };
export const KIND_LABEL: Record<string, string> = { REDEMPTION_UPDATE: "Redemption", CORRECTION: "Correction" };

/** Where the reminder clock stands, in words (the server computes it; nothing is recalculated here). */
export function reminderText(u: Pick<PortfolioUpdate, "stage_due" | "last_stage" | "business_days_elapsed">): string {
  const done = u.last_stage ? `last: ${u.last_stage.split(":")[0]}` : "no reminder yet";
  return u.stage_due ? `${u.stage_due} due · ${done}` : `${u.business_days_elapsed} business days · ${done}`;
}

export function PortfolioUpdatesPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(0);
  const [openOnly, setOpenOnly] = useState(true);
  const [kind, setKind] = useState("");
  const list = usePortfolioUpdates({ page: page + 1, open: openOnly, kind: kind || undefined });
  if (list.isError && moduleOff(list.error)) return <Alert severity="info">Portfolio updates are not available.</Alert>;
  const columns: Column<PortfolioUpdate>[] = [
    { key: "client", header: "Client", render: (u) => `${u.client.code} · ${u.client.name}` },
    { key: "kind", header: "Type", render: (u) => KIND_LABEL[u.kind] ?? u.kind },
    { key: "status", header: "Status", render: (u) => <StatusChip label={OBLIGATION_STATUS_LABEL[u.status] ?? u.status} tone={TONE[u.status] ?? "neutral"} /> },
    { key: "pending", header: "Pending items", render: (u) => u.pending_items },
    { key: "amount", header: "Outstanding", render: (u) => inr(u.outstanding_amount) },
    { key: "follow", header: "Next follow-up", render: (u) => day(u.next_followup_on) },
    { key: "clock", header: "Reminders", render: (u) => (
      <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        {u.overdue && <StatusChip label="Overdue" tone="error" />}
        {u.no_recipient && <StatusChip label="No recipient" tone="warning" />}
        <span>{reminderText(u)}</span>
      </Stack>) },
    { key: "open", header: "", render: (u) => <Button size="small" onClick={() => navigate(`/portfolio-updates/${u.id}`)}>Open</Button> },
  ];
  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Clients" title="Portfolio updates"
        subtitle="After a redemption is verified, the client's portfolio must be refreshed in a portfolio review that an Admin accepts." />
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: { sm: "center" } }}>
        <FormControlLabel label="Outstanding only" control={<Checkbox checked={openOnly} onChange={(e) => { setPage(0); setOpenOnly(e.target.checked); }} />} />
        <TextField select size="small" label="Type" value={kind} sx={{ minWidth: 180 }} onChange={(e) => { setPage(0); setKind(e.target.value); }}>
          <MenuItem value="">All</MenuItem>
          {Object.entries(KIND_LABEL).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
        </TextField>
      </Stack>
      {list.isError && (
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Box sx={{ flex: 1 }}><ApiErrorAlert error={list.error} /></Box>
          <Button onClick={() => void list.refetch()}>Retry</Button>
        </Stack>
      )}
      <DataTable caption="Portfolio updates" columns={columns} rows={list.data?.results ?? []} getRowId={(u) => u.id}
        loading={list.isPending || list.isFetching} total={list.data?.count ?? 0} page={page} onPageChange={setPage}
        emptyMessage={list.isError ? "Could not load the portfolio updates." : openOnly || kind ? "No portfolio updates match." : "There are no portfolio updates."} />
      <Typography variant="caption" color="text.secondary">Reminders and escalations are sent in the app by the system; they are not recalculated on this screen.</Typography>
    </Stack>
  );
}
