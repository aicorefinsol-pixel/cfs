/** Admin-only business-sourcing dashboard: totals, product / department split, employee
 * contribution and quarterly target progress, with filters. The server refuses non-Admins. */
import {
  Alert, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { sourcingApi, type AdminFilters } from "./sourcingApi";

const inr = (v: string | null | undefined) => (v == null ? "—" : `₹${Number(v).toLocaleString("en-IN")}`);

export function SourcingDashboardPage() {
  const [f, setF] = useState<AdminFilters>({});
  const set = (k: keyof AdminFilters, v: string) => setF((p) => ({ ...p, [k]: v || undefined }));
  const q = useQuery({ queryKey: ["sourcing", "dashboard", f], queryFn: () => sourcingApi.dashboard(f) });
  const d = q.data;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Business sourcing dashboard</Typography>
      <Paper sx={{ p: 2 }}>
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ flexWrap: "wrap" }}>
          <TextField select size="small" label="Product" value={f.product ?? ""} sx={{ minWidth: 140 }} onChange={(e) => set("product", e.target.value)}>
            <MenuItem value="">All</MenuItem>
            {["INSURANCE", "LOAN", "SIP", "LUMPSUM"].map((p) => <MenuItem key={p} value={p}>{p.charAt(0) + p.slice(1).toLowerCase()}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Status" value={f.status ?? ""} sx={{ minWidth: 150 }} onChange={(e) => set("status", e.target.value)}>
            <MenuItem value="">All</MenuItem>
            {["SUBMITTED", "ASSIGNED", "IN_PROGRESS", "COMPLETED", "NOT_INTERESTED", "FAILED", "CANCELLED"].map((s) => <MenuItem key={s} value={s}>{s.replace("_", " ").toLowerCase()}</MenuItem>)}
          </TextField>
          <TextField size="small" type="date" label="From" value={f.date_from ?? ""} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => set("date_from", e.target.value)} />
          <TextField size="small" type="date" label="To" value={f.date_to ?? ""} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => set("date_to", e.target.value)} />
          <TextField size="small" type="date" label="Quarter containing" value={f.quarter ?? ""} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => set("quarter", e.target.value)} />
        </Stack>
      </Paper>
      <ApiErrorAlert error={q.error} />
      {d && (
        <>
          <Alert severity="info">{d.quarter_label}. Credit is counted only for prospects the system auto-verified.</Alert>
          <Stack direction="row" spacing={2} sx={{ flexWrap: "wrap" }}>
            {[
              ["Prospects", d.totals.prospects], ["Auto-verified", d.totals.auto_verified], ["Clients created / linked", d.totals.clients_created],
              ["Not interested", d.totals.not_interested], ["Failed / cancelled", d.totals.failed_or_cancelled],
              ["Pending follow-ups", d.totals.pending_followups], ["Overdue follow-ups", d.totals.overdue_followups],
              ["Credited", inr(d.totals.credited_total)],
            ].map(([l, v]) => (
              <Paper key={String(l)} sx={{ p: 1.5, minWidth: 140 }}><Typography variant="caption">{l}</Typography><Typography variant="h3" component="p">{v}</Typography></Paper>
            ))}
          </Stack>
          <Paper sx={{ p: 2 }}>
            <Typography variant="h3" component="h2">By product and department</Typography>
            <Table size="small" aria-label="By product"><TableHead><TableRow><TableCell>Product</TableCell><TableCell>Total</TableCell><TableCell>Completed</TableCell></TableRow></TableHead>
              <TableBody>{d.by_product.map((r) => <TableRow key={r.product}><TableCell>{r.product}</TableCell><TableCell>{r.total}</TableCell><TableCell>{r.completed}</TableCell></TableRow>)}</TableBody></Table>
            <Table size="small" aria-label="By department" sx={{ mt: 2 }}><TableHead><TableRow><TableCell>Department</TableCell><TableCell>Total</TableCell><TableCell>Open</TableCell><TableCell>Completed</TableCell></TableRow></TableHead>
              <TableBody>{d.by_department.map((r) => <TableRow key={r.department}><TableCell>{r.department}</TableCell><TableCell>{r.total}</TableCell><TableCell>{r.open}</TableCell><TableCell>{r.completed}</TableCell></TableRow>)}</TableBody></Table>
          </Paper>
          <Paper sx={{ p: 2 }}>
            <Typography variant="h3" component="h2">Source employees</Typography>
            <Table size="small" aria-label="Employees"><TableHead><TableRow><TableCell>Employee</TableCell><TableCell>Submitted</TableCell><TableCell>Completed</TableCell><TableCell>Not interested</TableCell><TableCell>Credit</TableCell></TableRow></TableHead>
              <TableBody>{d.employees.map((e) => (
                <TableRow key={e.employee.id}><TableCell>{e.employee.full_name}</TableCell><TableCell>{e.submitted}</TableCell><TableCell>{e.completed}</TableCell><TableCell>{e.not_interested}</TableCell>
                  <TableCell>{Object.entries(e.credit_by_product).map(([p, c]) => `${p}: ${inr(c.amount)} (${c.count})`).join(" · ") || "—"}</TableCell></TableRow>
              ))}</TableBody></Table>
          </Paper>
          <Paper sx={{ p: 2 }}>
            <Typography variant="h3" component="h2">Quarterly targets</Typography>
            {d.targets.map((t) => (
              <div key={t.code}>
                <Typography variant="subtitle2" sx={{ mt: 1 }}>{t.code} · {t.product} · target {inr(t.target)}{t.min_average_ticket ? ` · min average ticket ${inr(t.min_average_ticket)}` : ""}</Typography>
                <Table size="small" aria-label={`Target ${t.code}`}><TableBody>
                  {t.employees.map((e) => <TableRow key={e.employee.id}><TableCell>{e.employee.full_name}</TableCell><TableCell>{inr(e.achieved)}</TableCell><TableCell>{e.pct == null ? "—" : `${e.pct}%`}</TableCell></TableRow>)}
                  {t.employees.length === 0 && <TableRow><TableCell>No credited business this quarter.</TableCell></TableRow>}
                </TableBody></Table>
              </div>
            ))}
          </Paper>
        </>
      )}
    </Stack>
  );
}
