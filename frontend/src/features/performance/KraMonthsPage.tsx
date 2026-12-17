import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, ApiError, isSummaryUnavailable } from "../../api/apiClient";
import { departmentsApi } from "../../api/endpoints";
import { PERM, type Employee, type KraListFilters, type KraListRow, type Paginated } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { istToday } from "../crm/rmDaily";
import { downloadKraExport, useKraCalculate, useKraMonths, type ExportFormat } from "./api";
import { MONTH_NAMES, STATUS_LABEL, monthName, points } from "./labels";

type Filters = Omit<KraListFilters, "page" | "page_size">;
const ANY = "";

function useBandNames() {
  return useQuery({
    queryKey: ["performance", "band-names"],
    queryFn: async () => {
      const schemes = await api<{ bands: { name: string }[] }[]>("/performance/band-schemes/");
      return Array.from(new Set(schemes.flatMap((s) => s.bands.map((b) => b.name)))).sort();
    },
  });
}

/** KRA months for HR / Admin (stored values, backend order). Exports contain every month matching
 * the filters, never just the visible page. HR (manage_performance) can calculate an employee's
 * month from here; the review itself happens on the month page. */
export function KraMonthsPage() {
  const navigate = useNavigate();
  const { hasPerm } = useAuth();
  const [calculating, setCalculating] = useState(false);
  const [filters, setFilters] = useState<Filters>({});
  const [page, setPage] = useState(0);
  const months = useKraMonths({ ...filters, page: page + 1 });
  const { data: departments = [] } = useQuery({ queryKey: ["departments"], queryFn: departmentsApi.list });
  const { data: employees } = useQuery({
    queryKey: ["employees", { page_size: 200 }],
    queryFn: () => api<Paginated<Employee>>("/employees/", { query: { page_size: 200 } }),
  });
  const { data: bands = [] } = useBandNames();
  const exporter = useMutation({
    mutationFn: ({ format, current }: { format: ExportFormat; current: Filters }) => downloadKraExport(format, current),
  });
  const set = (key: keyof Filters, raw: string) => {
    const value = raw === ANY ? undefined : ["year", "month", "employee", "department"].includes(key) ? Number(raw) : raw;
    setPage(0);
    exporter.reset();
    setFilters((current) => ({ ...current, [key]: value }));
  };

  const columns: Column<KraListRow>[] = [
    { key: "employee", header: "Employee", render: (r) => r.employee.full_name },
    { key: "department", header: "Department (at calculation)", render: (r) => r.department?.code ?? "—" },
    { key: "month", header: "Month", render: (r) => `${monthName(r.month)} ${r.year}` },
    { key: "status", header: "Status", render: (r) => `${STATUS_LABEL[r.status] ?? r.status}${r.provisional ? " (provisional)" : ""}` },
    { key: "final", header: "Final / applicable", render: (r) => `${points(r.final_total)} / ${points(r.max_points_applicable)}` },
    { key: "scaled", header: "Score (of 10)", render: (r) => (r.scaled_total === null || r.scaled_total === undefined ? "—" : points(r.scaled_total)) },
    { key: "band", header: "Band", render: (r) => r.band || "—" },
    { key: "open", header: "", render: (r) => <Button size="small" onClick={() => navigate(`/performance/months/${r.id}`)}>Open</Button> },
  ];

  const field = (key: keyof Filters, label: string, options: [string, string][], width = 170) => (
    <TextField select size="small" label={label} sx={{ width }} value={filters[key] === undefined ? ANY : String(filters[key])}
      onChange={(event) => set(key, event.target.value)}>
      <MenuItem value={ANY}>Any</MenuItem>
      {options.map(([value, text]) => <MenuItem key={value} value={value}>{text}</MenuItem>)}
    </TextField>
  );
  // Item K / N1: the company's year in IST, not the browser's time zone.
  const thisYear = Number(istToday().slice(0, 4));
  const years = Array.from({ length: 6 }, (_, i) => String(thisYear + 1 - i));

  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">KRA performance</Typography>
        <Typography color="text.secondary">Stored KRA months (0–10 points). The department is the one recorded when the month was calculated.</Typography>
      </Box>
      {hasPerm(PERM.managePerformance) && (
        <Box><Button variant="contained" onClick={() => setCalculating(true)}>Calculate month</Button></Box>
      )}
      <CalculateMonthDialog open={calculating} onClose={() => setCalculating(false)}
        onDone={(id) => { setCalculating(false); navigate(`/performance/months/${id}`); }} />
      <Stack direction="row" spacing={1} component="section" aria-label="Filters" sx={{ flexWrap: "wrap", rowGap: 1 }}>
        {field("year", "Year", years.map((y) => [y, y]), 120)}
        {field("month", "Month", MONTH_NAMES.map((name, i) => [String(i + 1), name]), 150)}
        {field("department", "Department", departments.map((d) => [String(d.id), d.code]), 150)}
        {field("employee", "Employee", (employees?.results ?? []).map((e) => [String(e.id), e.full_name]), 220)}
        {field("status", "Status", Object.entries(STATUS_LABEL), 160)}
        {field("band", "Band", bands.map((b) => [b, b]), 200)}
        {field("provisional", "Provisional", [["true", "Provisional"], ["false", "Month closed"]], 160)}
      </Stack>
      <Stack direction="row" component="section" aria-label="Export" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Button variant="outlined" disabled={exporter.isPending} onClick={() => exporter.mutate({ format: "csv", current: filters })}>Export CSV</Button>
        <Button variant="outlined" disabled={exporter.isPending} onClick={() => exporter.mutate({ format: "excel", current: filters })}>Export Excel</Button>
        <Typography variant="body2" color="text.secondary">
          {exporter.isPending ? "Preparing the export…"
            : exporter.isSuccess ? `Downloaded ${exporter.data}.`
              : "Exports include every month matching the filters above. The Excel file adds KPI details and the deduction records."}
        </Typography>
      </Stack>
      {exporter.isError && <ApiErrorAlert error={exporter.error} />}
      {months.isError && <ApiErrorAlert error={months.error} />}
      {!isSummaryUnavailable(months.error) && (
        <DataTable caption="KRA months" columns={columns} rows={months.data?.results ?? []} getRowId={(r) => r.id}
          loading={months.isPending || months.isFetching} total={months.data?.count ?? 0} page={page}
          onPageChange={setPage} emptyMessage={months.isError ? "Could not load the KRA months." : "No KRA months match the filters."} />
      )}
    </Stack>
  );
}

/** Every active employee (all pages), for the Calculate dialog. */
async function fetchAllEmployees(): Promise<Employee[]> {
  const rows: Employee[] = [];
  for (let page = 1; ; page += 1) {
    const body = await api<Paginated<Employee>>("/employees/", { query: { page_size: 200, page } });
    rows.push(...body.results);
    if (!body.next) return rows;
  }
}

function CalculateMonthDialog({ open, onClose, onDone }: {
  open: boolean; onClose: () => void; onDone: (id: number) => void;
}) {
  const { user } = useAuth();
  const all = useQuery({ queryKey: ["employees", "all-pages"], queryFn: fetchAllEmployees, enabled: open });
  // Nobody calculates their own month (no self-review): the backend refuses it, so it is not offered.
  const employees = (all.data ?? []).filter((e) => !(user && e.user?.id === user.id));
  // N1: default to the current month in IST (the company's calendar), never the browser's zone.
  const today = istToday();
  const [employee, setEmployee] = useState("");
  const [year, setYear] = useState(today.slice(0, 4));
  const [month, setMonth] = useState(String(Number(today.slice(5, 7))));
  const calculate = useKraCalculate();
  const fields = calculate.error instanceof ApiError ? calculate.error.fields : {};
  const close = () => { calculate.reset(); onClose(); };
  const yearOk = /^\d{4}$/.test(year.trim());
  return (
    <Dialog open={open} onClose={calculate.isPending ? undefined : close} fullWidth maxWidth="xs" aria-labelledby="calculate-title">
      <DialogTitle id="calculate-title">Calculate KRA month</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <DialogContentText>
            Calculates (or recalculates) the month with the employee's KPI plan for that month. A running month is provisional;
            a month under review or finalized is not recalculated.
          </DialogContentText>
          {all.isError && <ApiErrorAlert error={all.error} />}
          {calculate.error ? (
            <Alert severity="error" role="alert">
              {calculate.error instanceof ApiError ? calculate.error.message : "Something went wrong. Try again."}
            </Alert>
          ) : null}
          <TextField select size="small" label="Employee" value={employee} onChange={(e) => setEmployee(String(e.target.value))}
            error={!!fields.employee} helperText={fields.employee?.join(" ")}>
            {employees.map((e) => <MenuItem key={e.id} value={String(e.id)}>{e.full_name}</MenuItem>)}
          </TextField>
          <Stack direction="row" spacing={2}>
            <TextField size="small" label="Year" value={year} onChange={(e) => setYear(e.target.value)} sx={{ flex: 1 }}
              inputProps={{ inputMode: "numeric" }} error={!!fields.year || !yearOk} helperText={fields.year?.join(" ")} />
            <TextField select size="small" label="Month" value={month} onChange={(e) => setMonth(String(e.target.value))} sx={{ flex: 1 }}
              error={!!fields.month} helperText={fields.month?.join(" ")}>
              {MONTH_NAMES.map((name, i) => <MenuItem key={name} value={String(i + 1)}>{name}</MenuItem>)}
            </TextField>
          </Stack>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={calculate.isPending}>Cancel</Button>
        <Button variant="contained" disabled={!employee || !yearOk || calculate.isPending}
          onClick={() => calculate.mutate({ employee: Number(employee), year: Number(year), month: Number(month) }, {
            onSuccess: (data) => { calculate.reset(); onDone(data.id); },
          })}>
          {calculate.isPending ? "Calculating…" : "Calculate"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
