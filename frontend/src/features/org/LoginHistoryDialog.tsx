import { Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from "@mui/material";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { employeesApi } from "../../api/endpoints";
import type { Employee } from "../../api/types";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import type { DailyLogin } from "../../api/types";

export function LoginHistoryDialog({ employee, onClose }: { employee: Employee | null; onClose: () => void }) {
  // Dec 2026: the table now pages for real (it used to stay on page 1) and can be limited to a date range.
  const [page, setPage] = useState(0);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const params = { page: page + 1, ...(from ? { from } : {}), ...(to ? { to } : {}) };
  const { data, isFetching } = useQuery({
    queryKey: ["employee-logins", employee?.id, params], queryFn: () => employeesApi.logins(employee!.id, params),
    enabled: !!employee, placeholderData: keepPreviousData,
  });
  const columns: Column<DailyLogin>[] = [
    { key: "date", header: "Work date", render: (r) => r.work_date },
    { key: "login", header: "First login", render: (r) => <DateTimeText value={r.first_login_at} /> },
  ];
  return <Dialog open={!!employee} onClose={onClose} fullWidth maxWidth="md"><DialogTitle>Login history — {employee?.full_name}</DialogTitle><DialogContent><Stack spacing={2} sx={{ mt: 1 }}><Typography variant="body2" color="text.secondary">Daily login facts recorded by the backend.</Typography><Stack direction="row" spacing={2}><TextField size="small" label="From" type="date" value={from} InputLabelProps={{ shrink: true }} onChange={(e) => { setFrom(e.target.value); setPage(0); }} /><TextField size="small" label="To" type="date" value={to} InputLabelProps={{ shrink: true }} onChange={(e) => { setTo(e.target.value); setPage(0); }} /></Stack><DataTable caption="Login history" columns={columns} rows={data?.results ?? []} getRowId={(r) => r.work_date} loading={isFetching} total={data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="No login records found." /></Stack></DialogContent><DialogActions><Button onClick={onClose}>Close</Button></DialogActions></Dialog>;
}
