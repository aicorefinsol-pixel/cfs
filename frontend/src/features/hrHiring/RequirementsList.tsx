import { Button, Chip, MenuItem, Pagination, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hiringApi } from "./api";
import { SlaChip } from "./SlaChip";

const STATUS: Record<string, string> = { ACTIVE: "In progress", COMPLETED: "Completed", CANCELLED: "Cancelled" };

/** Paginated, filterable list. HR sees only the requirements assigned to them (the server scopes it). */
export function RequirementsList({ canCreate, onCreate }: { canCreate: boolean; onCreate: () => void }) {
  const [status, setStatus] = useState("");
  const [overdue, setOverdue] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const list = useQuery({
    queryKey: ["hiring-list", status, overdue, q, page],
    queryFn: () => hiringApi.list({ status: status || undefined, overdue: overdue || undefined, q: q || undefined, page, page_size: 15 }),
  });
  const pages = list.data ? Math.max(1, Math.ceil(list.data.count / list.data.page_size)) : 1;
  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ alignItems: { sm: "center" } }}>
          <TextField size="small" label="Search title" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
          <TextField select size="small" label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} sx={{ minWidth: 150 }}>
            <MenuItem value="">All</MenuItem>
            {Object.entries(STATUS).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Overdue" value={overdue} onChange={(e) => { setOverdue(e.target.value); setPage(1); }} sx={{ minWidth: 150 }}>
            <MenuItem value="">All</MenuItem>
            <MenuItem value="1">Overdue only</MenuItem>
          </TextField>
          {canCreate && <Button variant="contained" onClick={onCreate}>New requirement</Button>}
        </Stack>
        <ApiErrorAlert error={list.error} />
        {list.isLoading && <Typography>Loading requirements…</Typography>}
        {list.data && list.data.results.length === 0 && <Typography color="text.secondary">No hiring requirements match.</Typography>}
        {list.data && list.data.results.length > 0 && (
          <Table size="small" aria-label="Hiring requirements">
            <TableHead>
              <TableRow>
                <TableCell>Ref</TableCell><TableCell>Position</TableCell><TableCell>Department</TableCell><TableCell>HR owner</TableCell>
                <TableCell>Stage</TableCell><TableCell>Positions</TableCell><TableCell>Status</TableCell><TableCell>SLA</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {list.data.results.map((r) => (
                <TableRow key={r.id} hover>
                  <TableCell><RouterLink to={`/hr-hiring/requirements/${r.id}`}>{r.ref}</RouterLink></TableCell>
                  <TableCell>{r.title}</TableCell>
                  <TableCell>{r.department.name}</TableCell>
                  <TableCell>{r.hr_owner.name}</TableCell>
                  <TableCell>{r.stages.find((s) => s.stage === r.current_stage)?.label ?? "—"}</TableCell>
                  <TableCell>{r.positions_closed} / {r.vacancies}</TableCell>
                  <TableCell><Chip size="small" label={STATUS[r.status]} /></TableCell>
                  <TableCell><SlaChip sla={r.sla} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {pages > 1 && <Pagination count={pages} page={page} onChange={(_, p) => setPage(p)} />}
      </Stack>
    </Paper>
  );
}
