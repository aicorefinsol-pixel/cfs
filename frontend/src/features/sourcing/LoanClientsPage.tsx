/** Loan Client list. Only clients created or linked by completed Loan evidence appear here. */
import {
  Alert, Link, MenuItem, Pagination, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";
import { useDebounced } from "../insurance/ClientPolicyShared";
import { sourcingApi } from "./sourcingApi";

export function LoanClientsPage() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [loanType, setLoanType] = useState("");
  const [page, setPage] = useState(1);
  const s = useDebounced(search, 300);
  const t = useDebounced(loanType, 300);
  const q = useQuery({
    queryKey: ["sourcing", "loan-clients", s, status, t, page],
    queryFn: () => sourcingApi.loanClients({ search: s || undefined, status: status || undefined, loan_type: t || undefined, page }),
  });
  const rows = q.data?.results ?? [];
  const pages = q.data ? Math.max(1, Math.ceil(q.data.count / 25)) : 1;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Loan clients</Typography>
      <Alert severity="info">A Loan client appears here only after the loan processing employee submits valid disbursement evidence. The client owner is the processing employee; the source employee is shown separately.</Alert>
      <Paper sx={{ p: 2 }}>
        <Stack direction={{ xs: "column", md: "row" }} spacing={1}>
          <TextField size="small" label="Search name, mobile, client code or loan reference" value={search} fullWidth
            onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
          <TextField select size="small" label="Status" value={status} sx={{ minWidth: 150 }} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <MenuItem value="">All</MenuItem><MenuItem value="ACTIVE">Active</MenuItem><MenuItem value="CLOSED">Closed</MenuItem><MenuItem value="INACTIVE">Inactive</MenuItem>
          </TextField>
          <TextField size="small" label="Loan type" value={loanType} onChange={(e) => { setLoanType(e.target.value); setPage(1); }} />
        </Stack>
      </Paper>
      <ApiErrorAlert error={q.error} />
      <Table size="small" aria-label="Loan clients">
        <TableHead><TableRow>
          <TableCell>Code</TableCell><TableCell>Name</TableCell><TableCell>Mobile</TableCell><TableCell>Owner</TableCell><TableCell>Source</TableCell>
          <TableCell>Loans</TableCell><TableCell>Total disbursed</TableCell><TableCell>Last disbursed</TableCell><TableCell>Status</TableCell>
        </TableRow></TableHead>
        <TableBody>
          {rows.map((c) => (
            <TableRow key={c.id} hover>
              <TableCell><Link component={RouterLink} to={`/loan-clients/${c.id}`}>{c.client_code}</Link></TableCell>
              <TableCell>{c.name}</TableCell><TableCell>{c.mobile}</TableCell>
              <TableCell>{c.owner?.full_name ?? "—"}</TableCell><TableCell>{c.source_employee?.full_name ?? "—"}</TableCell>
              <TableCell>{c.loan_count ?? 1}</TableCell>
              <TableCell>{c.total_disbursed ? `₹${Number(c.total_disbursed).toLocaleString("en-IN")}` : "—"}</TableCell>
              <TableCell>{c.last_disbursed_on ? formatBusinessDate(c.last_disbursed_on) : "—"}{c.last_loan_type ? ` · ${c.last_loan_type}` : ""}</TableCell>
              <TableCell>{c.status_label}</TableCell>
            </TableRow>
          ))}
          {!q.isPending && rows.length === 0 && <TableRow><TableCell colSpan={9}>No Loan clients yet.</TableCell></TableRow>}
        </TableBody>
      </Table>
      {pages > 1 && <Pagination count={pages} page={page} onChange={(_, p) => setPage(p)} />}
    </Stack>
  );
}
