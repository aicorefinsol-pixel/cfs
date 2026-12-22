import { Box, Button, Checkbox, FormControlLabel, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import {
  LEAD_SOURCES,
  PERM,
  type LeadRow,
  type LeadStage,
} from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { ClosureQueue } from "./ClosureMarketing";
import { LeadFormDialog } from "./LeadFormDialog";
import { LEAD_SOURCE_LABEL, LEAD_STAGE_LABEL, RM_INACTIVE_LABEL } from "./labels";
import { useAssignableRms, useLeads } from "./queries";

export function LeadsPage() {
  const { hasPerm } = useAuth();
  const navigate = useNavigate();
  const [page, setPage] = useState(0);
  const [q, setQ] = useState("");
  const [stage, setStage] = useState<LeadStage | "">("");
  const [source, setSource] = useState("");
  const [showConverted, setShowConverted] = useState(false);
  // 19 Dec 2026: RM-wise filter (the real responsible-RM relationship, applied by the server so it works with paging, search and the other filters).
  const [rm, setRm] = useState("");
  const [creating, setCreating] = useState(false);
  const seesSource = hasPerm(PERM.viewLeadSource);
  // Admin is view-only for Lead Management, but still needs the RM-wise list filter.
  const canFilterByRm = hasPerm(PERM.assignLead) || hasPerm(PERM.viewAllLeads);
  const rms = useAssignableRms(canFilterByRm);
  // 18 Oct: the search box now reaches the backend (q), the Source filter is sent (honoured only
  // for source viewers) and converted leads are hidden unless asked for.
  const leads = useLeads({ page: page + 1, q, stage, source: seesSource ? source : "", assigned_rm: rm || undefined, include_converted: showConverted || "" });

  const columns: Column<LeadRow>[] = [
    { key: "ref", header: "Lead", render: (l) => <strong>{l.ref}</strong> },
    { key: "name", header: "Name", render: (l) => l.name },
    { key: "phone", header: "Phone", render: (l) => l.phone },
    { key: "city", header: "City", render: (l) => l.city || "—" },
    ...(seesSource ? [{ key: "source", header: "Source", render: (l: LeadRow) => (l.source ? LEAD_SOURCE_LABEL[l.source.code] : "—") }] : []),
    { key: "stage", header: "Stage", render: (l) => LEAD_STAGE_LABEL[l.stage] },
    { key: "rm", header: "Relationship Manager", render: (l) => <>{l.assigned_rm_name ?? "Unassigned"}{l.rm_inactive_reason && <Typography variant="caption" color="warning.main" display="block">{RM_INACTIVE_LABEL[l.rm_inactive_reason]}</Typography>}</> },
    { key: "created", header: "Created", render: (l) => <DateTimeText value={l.created_at} /> },
    { key: "open", header: "", render: (l) => <Button size="small" onClick={() => navigate(`/leads/${l.id}`)}>Open</Button> },
  ];
  return (
    <Stack spacing={2}>
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
        <Box>
          <Typography variant="h2" component="h1">Leads</Typography>
          <Typography color="text.secondary">All leads, their stage and who is working them.</Typography>
        </Box>
        {hasPerm(PERM.createLead) && <Button variant="contained" onClick={() => setCreating(true)}>New lead</Button>}
      </Stack>
      <Stack direction="row" spacing={2}>
        <TextField size="small" label="Search name, phone or lead ID" value={q} onChange={(e) => { setPage(0); setQ(e.target.value); }} />
        <TextField select size="small" label="Stage" value={stage} sx={{ minWidth: 160 }} onChange={(e) => {setPage(0);const value = e.target.value;if (value === "" || value in LEAD_STAGE_LABEL) {setStage(value as LeadStage | "");}}}>
          <MenuItem value="">All</MenuItem>
          {Object.entries(LEAD_STAGE_LABEL).map(([k, label]) => <MenuItem key={k} value={k}>{label}</MenuItem>)}
        </TextField>
        {seesSource && (
          <TextField select size="small" label="Source" value={source} sx={{ minWidth: 160 }} onChange={(e) => { setPage(0); setSource(e.target.value); }}>
            <MenuItem value="">All</MenuItem>
            {LEAD_SOURCES.map((s) => (
              <MenuItem key={s.code} value={s.code}>
                {LEAD_SOURCE_LABEL[s.code]}
              </MenuItem>
            ))}
          </TextField>
        )}
        {canFilterByRm && (
          <TextField select size="small" label="Relationship Manager" value={rm} sx={{ minWidth: 200 }} onChange={(e) => { setPage(0); setRm(e.target.value); }}>
            <MenuItem value="">All RMs</MenuItem>
            {(rms.data ?? []).map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.full_name}</MenuItem>)}
          </TextField>
        )}
        <FormControlLabel control={<Checkbox checked={showConverted} onChange={(e) => { setPage(0); setShowConverted(e.target.checked); }} />} label="Show converted" />
      </Stack>
      <ClosureQueue />
      {leads.isError && <ApiErrorAlert error={leads.error} />}
      <DataTable caption="Leads" columns={columns} rows={leads.data?.results ?? []} getRowId={(l) => l.id}
        loading={leads.isLoading} total={leads.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="No leads found." />
      {creating && <LeadFormDialog onClose={() => setCreating(false)} onSaved={(l) => { setCreating(false); navigate(`/leads/${l.id}`); }} />}
    </Stack>
  );
}
