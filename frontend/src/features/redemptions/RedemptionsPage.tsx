import { Alert, Box, Button, Checkbox, FormControlLabel, MenuItem, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import type { RedemptionExecution, RedemptionRequest } from "./api";
import { CreateRequestDialog } from "./Dialogs";
import { EXECUTION_STATUS_LABEL, inr, PRODUCT_LABEL, REQUEST_STATUS_LABEL } from "./labels";
import { day, ExecutionStatusChip, RequestStatusChip } from "./parts";
import { moduleOff, useExecutions, useRedemptionAccess, useRequests } from "./queries";

function Retry({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}><Box sx={{ flex: 1 }}><ApiErrorAlert error={error} /></Box><Button onClick={onRetry}>Retry</Button></Stack>;
}

function RequestsTab({ onOpen }: { onOpen: (id: number) => void }) {
  const [page, setPage] = useState(0);
  const [status, setStatus] = useState("");
  const [waiting, setWaiting] = useState(false);
  const list = useRequests({ page: page + 1, status: status || undefined, awaiting_verification: waiting });
  const columns: Column<RedemptionRequest>[] = [
    { key: "id", header: "Request", render: (r) => <strong>#{r.id}</strong> },
    { key: "client", header: "Client", render: (r) => `${r.client.code} · ${r.client.name}` },
    { key: "product", header: "Product", render: (r) => PRODUCT_LABEL[r.product_category] ?? r.product_category },
    { key: "requested", header: "Requested", render: (r) => inr(r.amounts.requested) },
    { key: "approved", header: "Approved", render: (r) => inr(r.amounts.approved) },
    { key: "verified", header: "Verified", render: (r) => inr(r.amounts.verified) },
    { key: "status", header: "Status", render: (r) => <RequestStatusChip status={r.status} /> },
    { key: "date", header: "Request date", render: (r) => day(r.request_date) },
    { key: "open", header: "", render: (r) => <Button size="small" onClick={() => onOpen(r.id)}>Open</Button> },
  ];
  const filtered = !!status || waiting;
  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: { sm: "center" } }}>
        <TextField select size="small" label="Status" value={status} sx={{ minWidth: 220 }} onChange={(e) => { setPage(0); setStatus(e.target.value); }}>
          <MenuItem value="">All</MenuItem>
          {Object.entries(REQUEST_STATUS_LABEL).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
        </TextField>
        <FormControlLabel label="Has an execution waiting for verification" control={<Checkbox checked={waiting} onChange={(e) => { setPage(0); setWaiting(e.target.checked); }} />} />
      </Stack>
      {list.isError && <Retry error={list.error} onRetry={() => void list.refetch()} />}
      <DataTable caption="Redemption requests" columns={columns} rows={list.data?.results ?? []} getRowId={(r) => r.id}
        loading={list.isPending || list.isFetching} total={list.data?.count ?? 0} page={page} onPageChange={setPage}
        emptyMessage={list.isError ? "Could not load the requests." : filtered ? "No requests match the selected filters." : "There are no redemption requests yet."} />
    </Stack>
  );
}

function ExecutionsTab({ onOpen }: { onOpen: (id: number) => void }) {
  const [page, setPage] = useState(0);
  const [status, setStatus] = useState("");
  const list = useExecutions({ page: page + 1, status: status || undefined });
  const columns: Column<RedemptionExecution>[] = [
    { key: "id", header: "Execution", render: (x) => <strong>#{x.id}</strong> },
    { key: "client", header: "Client", render: (x) => `${x.client.code} · ${x.client.name}` },
    { key: "request", header: "Request", render: (x) => `#${x.request}` },
    { key: "amount", header: "Amount", render: (x) => inr(x.amount) },
    { key: "date", header: "Execution date", render: (x) => day(x.execution_date) },
    { key: "reference", header: "Reference", render: (x) => x.reference },
    { key: "status", header: "Status", render: (x) => <ExecutionStatusChip status={x.status} /> },
    { key: "open", header: "", render: (x) => <Button size="small" onClick={() => onOpen(x.id)}>Open</Button> },
  ];
  return (
    <Stack spacing={2}>
      <TextField select size="small" label="Execution status" value={status} sx={{ maxWidth: 260 }} onChange={(e) => { setPage(0); setStatus(e.target.value); }}>
        <MenuItem value="">All</MenuItem>
        {Object.entries(EXECUTION_STATUS_LABEL).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
      </TextField>
      {list.isError && <Retry error={list.error} onRetry={() => void list.refetch()} />}
      <DataTable caption="Redemption executions" columns={columns} rows={list.data?.results ?? []} getRowId={(x) => x.id}
        loading={list.isPending || list.isFetching} total={list.data?.count ?? 0} page={page} onPageChange={setPage}
        emptyMessage={list.isError ? "Could not load the executions." : status ? "No executions match the selected status." : "There are no executions yet."} />
    </Stack>
  );
}

export function RedemptionsPage() {
  const navigate = useNavigate();
  const access = useRedemptionAccess();
  const [tab, setTab] = useState<"requests" | "executions">("requests");
  const [creating, setCreating] = useState(false);
  if (access.isPending) return <Typography>Loading…</Typography>;
  if (moduleOff(access.error)) return <Alert severity="info">Redemptions are not available.</Alert>;
  if (access.isError) return <Retry error={access.error} onRetry={() => void access.refetch()} />;
  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Operations" title="Redemptions" subtitle="Requests to redeem a client's investment, and the executions recorded against them."
        actions={access.data.can_create ? <Button variant="contained" onClick={() => setCreating(true)}>New request</Button> : undefined} />
      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="Redemption views">
        <Tab value="requests" label="Requests" /><Tab value="executions" label="Executions" />
      </Tabs>
      {tab === "requests" ? <RequestsTab onOpen={(id) => navigate(`/redemptions/requests/${id}`)} /> : <ExecutionsTab onOpen={(id) => navigate(`/redemptions/executions/${id}`)} />}
      {creating && <CreateRequestDialog access={access.data} open onClose={() => setCreating(false)} onCreated={(id) => navigate(`/redemptions/requests/${id}`)} />}
    </Stack>
  );
}
