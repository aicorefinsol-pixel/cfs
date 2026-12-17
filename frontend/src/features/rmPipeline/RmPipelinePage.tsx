import { Alert, Box, Chip, Link, Stack, Tab, Tabs, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { pipelineApi } from "../../api/endpoints";
import type { PipelineBucket, PipelinePendingRow, PipelineRow } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";

const BUCKET_LABEL: Record<PipelineBucket, string> = { overdue: "Overdue", today: "Due today", upcoming: "Upcoming", other: "No follow-up" };
const BUCKET_COLOR: Record<PipelineBucket, "error" | "warning" | "info" | "default"> = { overdue: "error", today: "warning", upcoming: "info", other: "default" };

const OUTCOME_LABEL: Record<string, string> = { CONVERT: "Convert to client", NOT_INTERESTED: "Not Interested", WON: "Won", LOST: "Lost" };

export const overdueText = (seconds: number) => {
  if (seconds <= 0) return "—";
  const d = Math.floor(seconds / 86400), h = Math.floor((seconds % 86400) / 3600), m = Math.floor((seconds % 3600) / 60);
  return d > 0 ? `${d}d ${h}h` : h > 0 ? `${h}h ${m}m` : `${m}m`;
};

type PipelineTab = "leads" | "clients" | "pending";

/** The RM's pipeline, in three separate places so nothing is mixed up:
 *  - Lead pipeline: Interested DM leads. They end only by Convert to Client or Not Interested.
 *  - Client opportunities: existing clients. They end Won or Lost.
 *  - Pending closure: Not Interested requests waiting for Marketing / Admin. Not active, never stale. */
export function RmPipelinePage() {
  const list = useQuery({ queryKey: ["rm-pipeline"], queryFn: pipelineApi.list });
  const [tab, setTab] = useState<PipelineTab>("leads");
  const items = list.data?.items ?? [];
  const leadItems = items.filter((r) => r.kind === "DM_LEAD");
  const clientItems = items.filter((r) => r.kind === "CLIENT");
  const pending = list.data?.pending_closure ?? [];
  const columns: Column<PipelineRow>[] = [
    { key: "name", header: "Client / lead", render: (r) => <Link component={RouterLink} to={`/crm/rm-pipeline/${r.id}`}>{r.name}</Link> },
    { key: "kind", header: "Type", render: (r) => (r.kind === "DM_LEAD" ? "Interested lead" : "Client opportunity") },
    { key: "products", header: "Products", render: (r) => (r.products.length ? r.products.join(", ") : "Not proposed yet") },
    { key: "status", header: "Status", render: (r) => <Chip size="small" color={BUCKET_COLOR[r.bucket]} label={BUCKET_LABEL[r.bucket]} /> },
    { key: "followup", header: "Follow-up", render: (r) => (r.followup_at ? <DateTimeText value={r.followup_at} /> : "—") },
    { key: "last", header: "Last actual activity", render: (r) => (r.last_activity_at ? <DateTimeText value={r.last_activity_at} /> : "None yet") },
    { key: "overdue", header: "Overdue by", render: (r) => overdueText(r.overdue_seconds) },
    { key: "ends", header: "Can end as", render: (r) => r.allowed_outcomes.map((o) => OUTCOME_LABEL[o]).join(" / ") },
    { key: "open", header: "", render: (r) => <Link component={RouterLink} to={`/crm/rm-pipeline/${r.id}`}>Open</Link> },
  ];
  const pendingColumns: Column<PipelinePendingRow>[] = [
    { key: "name", header: "Lead", render: (r) => <Link component={RouterLink} to={`/crm/rm-pipeline/${r.id}`}>{r.name}</Link> },
    { key: "when", header: "Requested", render: (r) => (r.requested_at ? <DateTimeText value={r.requested_at} /> : "—") },
    { key: "reason", header: "Reason given", render: (r) => r.reason || "—" },
    { key: "state", header: "State", render: () => <Chip size="small" label="Waiting for Marketing / Admin" /> },
  ];
  const counts = list.data?.counts;
  const rows = tab === "leads" ? leadItems : clientItems;
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">My pipeline</Typography>
        <Typography color="text.secondary">A proposal or an interested answer is not business. Only a verified request is.</Typography>
      </Box>
      {list.isError && <ApiErrorAlert error={list.error} />}
      {counts && (
        <Stack direction="row" spacing={1} role="status" aria-label="Pipeline counts" useFlexGap sx={{ flexWrap: "wrap" }}>
          {(Object.keys(BUCKET_LABEL) as PipelineBucket[]).map((b) => <Chip key={b} color={BUCKET_COLOR[b]} variant={counts[b] ? "filled" : "outlined"} label={`${BUCKET_LABEL[b]}: ${counts[b]}`} />)}
        </Stack>
      )}
      <Tabs value={tab} onChange={(_, v: PipelineTab) => setTab(v)} aria-label="Pipeline sections" variant="scrollable" scrollButtons="auto">
        <Tab value="leads" label={`Lead pipeline (${leadItems.length})`} />
        <Tab value="clients" label={`Client opportunities (${clientItems.length})`} />
        <Tab value="pending" label={`Pending closure (${pending.length})`} />
      </Tabs>
      {list.data && tab !== "pending" && !rows.length && (
        <Alert severity="info">{tab === "leads" ? "No Interested leads. Mark an assigned lead Interested to start; it then leaves your Assigned list and lives here." : "No client opportunities yet."}</Alert>
      )}
      {tab === "pending" ? (
        <>
          <Alert severity="info">These Not Interested requests wait for a decision. They are not active pipeline and are never counted as stale. If a request is rejected the lead returns to your Lead pipeline.</Alert>
          <DataTable caption="Pending closure" columns={pendingColumns} rows={pending} getRowId={(r) => r.id} loading={list.isLoading}
            total={pending.length} page={0} onPageChange={() => undefined} emptyMessage="No requests waiting." />
        </>
      ) : (
        <DataTable caption={tab === "leads" ? "Lead pipeline" : "Client opportunities"} columns={columns} rows={rows} getRowId={(r) => r.id} loading={list.isLoading}
          total={rows.length} page={0} onPageChange={() => undefined} emptyMessage="No pipeline items." />
      )}
    </Stack>
  );
}
