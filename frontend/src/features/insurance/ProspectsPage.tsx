import { Box, Button, Chip, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { PROSPECT_STATUSES, type ProspectRow, type ProspectStatus } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { ProspectFormDialog } from "./ProspectFormDialog";
import { PROSPECT_STATUS_LABEL, formatPremium } from "./labels";
import { useInsuranceOptions, useProspects } from "./queries";

const typeText = (p: ProspectRow) => (p.insurance_type_details ? `${p.insurance_type.label}: ${p.insurance_type_details}` : p.insurance_type.label);

export function ProspectStatusChip({ status }: { status: ProspectStatus }) {
  const color = status === "CONVERTED" ? "success" : status === "NOT_INTERESTED" ? "default" : status === "ON_HOLD" ? "warning" : "primary";
  return <Chip size="small" color={color} variant={status === "NEW" ? "outlined" : "filled"} label={PROSPECT_STATUS_LABEL[status]} />;
}

/** Waits until typing pauses, so the search box does not send one request per keystroke. */
function useDebounced<T>(value: T, delayMs = 300): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return settled;
}

/** Shared list: every user with Insurance access sees every prospect. */
export function ProspectsPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(0);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<ProspectStatus | "">("");
  const [insuranceType, setInsuranceType] = useState<number | "">("");
  const [creating, setCreating] = useState(false);
  const options = useInsuranceOptions();
  const search = useDebounced(q.trim());
  const prospects = useProspects({
    page: page + 1,
    q: search,
    status: status || undefined,
    insurance_type:
      insuranceType === "" ? undefined : Number(insuranceType),
  });
  const filtered = Boolean(search || status || insuranceType);

  const columns: Column<ProspectRow>[] = [
    { key: "serial", header: "Serial", render: (p) => <strong>{p.serial}</strong> },
    { key: "name", header: "Prospect", render: (p) => p.name },
    { key: "type", header: "Insurance type", render: typeText },
    { key: "status", header: "Status", render: (p) => <ProspectStatusChip status={p.status} /> },
    { key: "premium", header: "Est. premium", render: (p) => formatPremium(p.estimated_premium) },
    { key: "responsible", header: "Responsible", render: (p) => p.responsible_employee?.full_name ?? "—" },
    { key: "updated", header: "Updated", render: (p) => <DateTimeText value={p.updated_at} /> },
    { key: "open", header: "", render: (p) => <Button size="small" onClick={() => navigate(`/insurance/prospects/${p.id}`)} aria-label={`Open ${p.serial}`}>Open</Button> },
  ];

  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}>
        <Box>
          <Typography variant="h2" component="h1">Insurance prospects</Typography>
          <Typography color="text.secondary">Shared list of insurance prospects, their status and who is responsible.</Typography>
        </Box>
        <Button variant="contained" onClick={() => setCreating(true)}>New prospect</Button>
      </Stack>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField size="small" label="Search name or serial" value={q} sx={{ minWidth: 240 }}
          onChange={(e) => { setPage(0); setQ(e.target.value); }} />
        <TextField select size="small" label="Status" value={status} sx={{ minWidth: 170 }}
          onChange={(e) => { setPage(0); setStatus(e.target.value as ProspectStatus | ""); }}>
          <MenuItem value="">All statuses</MenuItem>
          {PROSPECT_STATUSES.map((s) => (
            <MenuItem key={s.code} value={s.code}>
              {s.label}
            </MenuItem>
          ))}
        </TextField>
        <TextField select size="small" label="Insurance type" value={insuranceType === "" ? "" : String(insuranceType)} sx={{ minWidth: 190 }}
          onChange={(e) => { setPage(0); setInsuranceType(e.target.value ? Number(e.target.value) : ""); }}>
          <MenuItem value="">All types</MenuItem>
          {(options.data?.insurance_types ?? []).map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.label}</MenuItem>)}
        </TextField>
      </Stack>
      {prospects.isError && <ApiErrorAlert error={prospects.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption="Insurance prospects" columns={columns} rows={prospects.data?.results ?? []} getRowId={(p) => p.id}
          loading={prospects.isLoading || prospects.isFetching} total={prospects.data?.count ?? 0} page={page} onPageChange={setPage}
          emptyMessage={filtered ? "No prospects match these filters." : "No insurance prospects yet. Add the first one with New prospect."} />
      </Box>
      {creating && <ProspectFormDialog onClose={() => setCreating(false)} onSaved={(p) => { setCreating(false); navigate(`/insurance/prospects/${p.id}`); }} />}
    </Stack>
  );
}
