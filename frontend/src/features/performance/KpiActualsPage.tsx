import { Alert, Box, Button, LinearProgress, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { kpiActualsApi } from "../../api/endpoints";
import type { KpiActualEntryRow } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

/** MIS / Ops enter an evidence-backed actual for a MANUAL_ACTUAL plan component (policy s11: a
 * figure without evidence scores zero; employees never enter their own results). P-03 (round 2):
 * the month, then an employee whose plan has MIS-entered components (never yourself), then one of
 * those components - no raw IDs. A finalized month is shown locked; the server re-checks all of it. */
/** N1 (27 Oct 2026): every entry recorded for the chosen employee-month, oldest first, so MIS
 * and reviewers can see what was entered and which entries a correction superseded. Read-only:
 * the same GET /performance/actuals/ the backend already serves. */
function EntriesTable({ rows }: { rows: KpiActualEntryRow[] }) {
  const superseded = new Set(rows.map((r) => r.supersedes).filter((id): id is number => id !== null));
  return (
    <Paper variant="outlined" component="section" aria-label="Entered actuals" sx={{ p: 2 }}>
      <Typography variant="h6" component="h2">Entered actuals</Typography>
      {rows.length === 0 ? (
        <Typography color="text.secondary">No actual has been entered for this employee and month yet.</Typography>
      ) : (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small" aria-label="Entered actuals for the month">
            <TableHead><TableRow>
              <TableCell>Component</TableCell><TableCell>Actual</TableCell><TableCell>Evidence</TableCell>
              <TableCell>Note</TableCell><TableCell>Entered by</TableCell><TableCell>Entered at</TableCell><TableCell>State</TableCell>
            </TableRow></TableHead>
            <TableBody>{rows.map((r) => (
              <TableRow key={r.id}>
                <TableCell>{r.component_label}</TableCell><TableCell>{r.actual_value}</TableCell>
                <TableCell>{r.evidence_ref}</TableCell><TableCell>{r.note || "—"}</TableCell>
                <TableCell>{r.entered_by}</TableCell><TableCell><DateTimeText value={r.entered_at} /></TableCell>
                <TableCell>{superseded.has(r.id) ? "Superseded by a correction" : "Current"}</TableCell>
              </TableRow>
            ))}</TableBody>
          </Table>
        </Box>
      )}
    </Paper>
  );
}

export function KpiActualsPage() {
  const qc = useQueryClient();
  const [month, setMonth] = useState("");
  const [employee, setEmployee] = useState("");
  const [component, setComponent] = useState("");
  const [form, setForm] = useState({ actual_value: "", evidence_ref: "", note: "" });
  const [saved, setSaved] = useState(false);
  const year = Number(month.slice(0, 4));
  const monthNo = Number(month.slice(5, 7));
  const employees = useQuery({
    queryKey: ["kpi-actuals", "employees", month], enabled: !!month,
    queryFn: () => kpiActualsApi.eligibleEmployees(year, monthNo),
  });
  const components = useQuery({
    queryKey: ["kpi-actuals", "components", employee, month], enabled: !!month && !!employee,
    queryFn: () => kpiActualsApi.eligibleComponents(Number(employee), year, monthNo),
  });
  const entries = useQuery({
    queryKey: ["kpi-actuals", "entries", employee, month], enabled: !!month && !!employee,
    queryFn: () => kpiActualsApi.list({ employee: Number(employee), year, month: monthNo }),
  });
  const chosen = components.data?.components.find((c) => String(c.component) === component);
  const correction = !!chosen && chosen.current_value !== null;
  const locked = components.data?.month_finalized === true;
  const save = useMutation({
    mutationFn: () => kpiActualsApi.enter({ employee: Number(employee), year, month: monthNo, component: Number(component),
      actual_value: form.actual_value, evidence_ref: form.evidence_ref, note: form.note }),
    onSuccess: async () => {
      setSaved(true);
      setForm({ actual_value: "", evidence_ref: "", note: "" });
      await qc.invalidateQueries({ queryKey: ["kpi-actuals", "components"] });
      await qc.invalidateQueries({ queryKey: ["kpi-actuals", "entries"] });
    },
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => { setSaved(false); setForm({ ...form, [k]: e.target.value }); };
  const ready = !!chosen && !locked && form.actual_value.trim() && form.evidence_ref.trim() && (!correction || form.note.trim());
  return (
    <Stack spacing={2} sx={{ maxWidth: 560 }}>
      <Box><Typography variant="h2" component="h1">KPI actuals</Typography>
        <Typography color="text.secondary">Enter the actual for a KPI component that the system cannot measure, with its evidence reference.</Typography></Box>
      <TextField type="month" label="Month" value={month} slotProps={{ inputLabel: { shrink: true } }}
        onChange={(e) => { setMonth(e.target.value); setEmployee(""); setComponent(""); setSaved(false); }} />
      {employees.isLoading && <LinearProgress aria-label="Loading employees" />}
      {employees.isError && <ApiErrorAlert error={employees.error} />}
      {month && employees.data && employees.data.length === 0 && (
        <Alert severity="info">No employee has an MIS-entered KPI component in this month&apos;s plan.</Alert>
      )}
      <TextField select label="Employee" value={employee} disabled={!employees.data?.length}
        onChange={(e) => { setEmployee(e.target.value); setComponent(""); setSaved(false); }}>
        {(employees.data ?? []).map((e) => <MenuItem key={e.id} value={String(e.id)}>{e.full_name} · {e.department} · {e.plan}</MenuItem>)}
      </TextField>
      {components.isLoading && <LinearProgress aria-label="Loading KPI components" />}
      {components.isError && <ApiErrorAlert error={components.error} />}
      {locked && <Alert severity="warning">This month is finalized: actuals can no longer change (it must be reopened first).</Alert>}
      <TextField select label="KPI component" value={component} disabled={!components.data?.components.length || locked}
        onChange={(e) => { setComponent(e.target.value); setSaved(false); }}>
        {(components.data?.components ?? []).map((c) => (
          <MenuItem key={c.component} value={String(c.component)}>{c.kpi_name} · {c.label}</MenuItem>
        ))}
      </TextField>
      {chosen && (
        <Typography variant="body2" color="text.secondary" aria-label="Component details">
          Target {chosen.target_value ?? "not set"}{chosen.unit ? ` (${chosen.unit})` : ""}
          {correction ? ` · current actual ${chosen.current_value} (evidence: ${chosen.current_evidence_ref})` : " · no actual entered yet"}
        </Typography>
      )}
      <TextField label="Actual value" value={form.actual_value} onChange={set("actual_value")} disabled={!chosen || locked}
        error={!!fieldErr(save.error, "actual_value")} helperText={fieldErr(save.error, "actual_value")} />
      <TextField label="Evidence reference" required value={form.evidence_ref} onChange={set("evidence_ref")} disabled={!chosen || locked}
        error={!!fieldErr(save.error, "evidence_ref")} helperText={fieldErr(save.error, "evidence_ref") ?? "Report reference, file or log. A figure without evidence does not count."} />
      <TextField label={correction ? "Correction note (required)" : "Note (optional)"} required={correction} value={form.note} onChange={set("note")}
        disabled={!chosen || locked} error={!!fieldErr(save.error, "note")} helperText={fieldErr(save.error, "note")} />
      <ApiErrorAlert error={save.error} />
      {saved && <Alert severity="success" role="status">Actual saved. It counts when the month is (re)calculated.</Alert>}
      <Box><Button variant="contained" disabled={!ready || save.isPending} onClick={() => save.mutate()}>Save actual</Button></Box>
      {entries.isLoading && <LinearProgress aria-label="Loading entered actuals" />}
      {entries.isError && <ApiErrorAlert error={entries.error} />}
      {entries.data && <EntriesTable rows={entries.data} />}
    </Stack>
  );
}
