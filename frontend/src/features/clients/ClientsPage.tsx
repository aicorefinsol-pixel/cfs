import { Box, Button, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { clientsApi } from "../../api/endpoints";
import type { ClientRow, KycStatus } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { AddClientDialog } from "./AddClientDialog";

export const KYC_LABEL: Record<KycStatus, string> = { UNKNOWN: "Not recorded", PENDING: "Pending", COMPLETED: "Completed" };
/** N1 (27 Oct 2026): a client stays visibly "Not verified" until onboarding / KYC verification is
 * recorded as completed. Display only: KYC values, filters and the API are unchanged. */
export const KYC_VERIFICATION_LABEL: Record<KycStatus, string> = {
  UNKNOWN: "Not verified (KYC not recorded)", PENDING: "Not verified (KYC pending)", COMPLETED: "Verified (KYC completed)",
};

/** RMs see their own clients; Admin / Boss / MIS see all (masked PAN / mobile for Boss and MIS). */
export function ClientsPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(0);
  const [q, setQ] = useState("");
  const [active, setActive] = useState("true");
  const [kyc, setKyc] = useState("");
  const [adding, setAdding] = useState(false);
  // The server decides who may add a client; a failed or pending check shows no button.
  const addAccess = useQuery({ queryKey: ["clients", "add-access"], queryFn: clientsApi.addAccess });
  // A new client is active with KYC not recorded: clear anything that would hide it.
  const showNewClient = () => { setPage(0); setQ(""); setActive("true"); setKyc(""); };
  const clients = useQuery({
    queryKey: ["clients", "list", page, q, active, kyc],
    queryFn: () => clientsApi.list({ page: page + 1, q, is_active: active, kyc_status: kyc }),
  });
  const columns: Column<ClientRow>[] = [
    { key: "code", header: "Client ID", render: (c) => <strong>{c.client_code}</strong> },
    { key: "name", header: "Name", render: (c) => c.name },
    { key: "mobile", header: "Mobile", render: (c) => c.mobile },
    { key: "city", header: "City", render: (c) => c.city || "—" },
    { key: "type", header: "Client type", render: (c) => c.client_type?.label ?? "—" },
    { key: "potential", header: "Potential", render: (c) => c.potential?.label ?? "—" },
    { key: "kyc", header: "KYC", render: (c) => KYC_VERIFICATION_LABEL[c.kyc_status] },
    { key: "rm", header: "Relationship Manager", render: (c) => c.assigned_rm_name },
    { key: "since", header: "Onboarded", render: (c) => <DateTimeText value={c.onboarded_at} /> },
    { key: "open", header: "", render: (c) => <Button size="small" onClick={() => navigate(`/clients/${c.id}`)}>Open</Button> },
  ];
  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} justifyContent="space-between" alignItems={{ sm: "center" }}>
        <Box>
          <Typography variant="h2" component="h1">Clients</Typography>
          <Typography color="text.secondary">Client IDs are never reused; clients are never deleted.</Typography>
        </Box>
        {addAccess.data?.can_add === true && <Button variant="contained" onClick={() => setAdding(true)}>Add Client</Button>}
      </Stack>
      {adding && <AddClientDialog onClose={() => setAdding(false)} onAdded={showNewClient} />}
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField size="small" label="Search ID, name, mobile, e-mail or city" value={q} onChange={(e) => { setPage(0); setQ(e.target.value); }} />
        <TextField select size="small" label="Status" value={active} sx={{ minWidth: 140 }} onChange={(e) => { setPage(0); setActive(e.target.value); }}>
          <MenuItem value="true">Active</MenuItem><MenuItem value="false">Deactivated</MenuItem><MenuItem value="">All</MenuItem>
        </TextField>
        <TextField select size="small" label="KYC" value={kyc} sx={{ minWidth: 140 }} onChange={(e) => { setPage(0); setKyc(e.target.value); }}>
          <MenuItem value="">All</MenuItem>
          {(Object.keys(KYC_LABEL) as KycStatus[]).map((k) => <MenuItem key={k} value={k}>{KYC_LABEL[k]}</MenuItem>)}
        </TextField>
      </Stack>
      {clients.isError && <ApiErrorAlert error={clients.error} />}
      <DataTable caption="Clients" columns={columns} rows={clients.data?.results ?? []} getRowId={(c) => c.id}
        loading={clients.isLoading} total={clients.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="No clients found." />
    </Stack>
  );
}
