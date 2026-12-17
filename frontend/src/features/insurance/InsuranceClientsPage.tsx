/** Insurance Client Master list. Separate from the CFS Client Master (/clients). */
import { Box, Button, MenuItem, Stack, Tab, Tabs, TextField } from "@mui/material";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import type { InsuranceClient } from "./clientPolicyApi";
import { useInsuranceClients, useUnassignedClients } from "./clientPolicyQueries";
import { ActiveChip, useDebounced } from "./ClientPolicyShared";
import { InsuranceClientFormDialog } from "./InsuranceClientFormDialog";
import { useCanChooseResponsible } from "./ResponsibleEmployeeField";

export function InsuranceClientsPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(0);
  const [q, setQ] = useState("");
  const [active, setActive] = useState<"" | "true" | "false">("true");
  const [creating, setCreating] = useState(false);
  // Insurance Manager only: the queue of clients nobody is responsible for yet.
  const isManager = useCanChooseResponsible();
  const [tab, setTab] = useState<"mine" | "unassigned">("mine");
  const unassignedView = isManager && tab === "unassigned";
  const search = useDebounced(q.trim());
  const mine = useInsuranceClients({ page: page + 1, q: search || undefined, active: active === "" ? undefined : active === "true" }, !unassignedView);
  const queue = useUnassignedClients({ page: page + 1, q: search || undefined }, unassignedView);
  const clients = unassignedView ? queue : mine;
  const filtered = Boolean(search) || (!unassignedView && active !== "true");

  const columns: Column<InsuranceClient>[] = [
    { key: "name", header: "Client", render: (c) => <strong>{c.name}</strong> },
    { key: "mobile", header: "Mobile", render: (c) => c.mobile },
    { key: "policies", header: "Active policies", render: (c) => c.active_policy_count },
    { key: "responsible", header: "Responsible", render: (c) => c.responsible_employee?.full_name ?? "—" },
    { key: "rm", header: "Business RM", render: (c) => c.original_business_rm?.full_name ?? "—" },
    { key: "prospect", header: "Linked prospect", render: (c) => c.source_prospect?.serial ?? "—" },
    { key: "status", header: "Status", render: (c) => <ActiveChip active={c.is_active} /> },
    { key: "open", header: "", render: (c) => <Button size="small" onClick={() => navigate(`/insurance/clients/${c.id}`)} aria-label={`Open ${c.name}`}>Open</Button> },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Insurance" title="Insurance clients"
        subtitle="Clients who hold insurance policies with us. This list is separate from the CFS Client Master."
        actions={<Button variant="contained" onClick={() => setCreating(true)}>New client</Button>} />
      {isManager && (
        <Tabs value={tab} onChange={(_, v: "mine" | "unassigned") => { setPage(0); setTab(v); }} aria-label="Client lists">
          <Tab value="mine" label="My clients" />
          <Tab value="unassigned" label="Unassigned clients" />
        </Tabs>
      )}
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField size="small" label="Search name or mobile" value={q} sx={{ minWidth: 240 }}
          helperText="Mobile search needs at least 4 digits."
          onChange={(e) => { setPage(0); setQ(e.target.value); }} />
        {!unassignedView && <TextField select size="small" label="Status" value={active} sx={{ minWidth: 170 }}
          onChange={(e) => { setPage(0); setActive(e.target.value as typeof active); }}>
          <MenuItem value="">All clients</MenuItem>
          <MenuItem value="true">Active</MenuItem>
          <MenuItem value="false">Inactive</MenuItem>
        </TextField>}
      </Stack>
      {clients.isError && <ApiErrorAlert error={clients.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption={unassignedView ? "Unassigned insurance clients" : "Insurance clients"} columns={columns} rows={clients.data?.results ?? []} getRowId={(c) => c.id}
          loading={clients.isLoading || clients.isFetching} total={clients.data?.count ?? 0} page={page} onPageChange={setPage}
          emptyMessage={filtered ? "No clients match these filters." : unassignedView ? "No unassigned clients." : "No insurance clients yet. Add the first one with New client."} />
      </Box>
      {creating && (
        <InsuranceClientFormDialog onClose={() => setCreating(false)}
          onSaved={(c) => { setCreating(false); navigate(`/insurance/clients/${c.id}`); }} />
      )}
    </Stack>
  );
}
