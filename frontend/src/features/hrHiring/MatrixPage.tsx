import { Alert, Button, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hiringApi } from "./api";

const milli = (v: string) => Math.round(Number(v) * 1000);

/** H10 stage weights. Admin edits by creating a NEW version (never by overwriting); the Boss reads.
 * The required total comes from the server (the current matrix), never from this file. */
export function MatrixPage() {
  const qc = useQueryClient();
  const matrix = useQuery({ queryKey: ["hiring-matrix"], queryFn: hiringApi.matrix });
  const access = useQuery({ queryKey: ["hiring-access"], queryFn: hiringApi.access });
  const [w, setW] = useState({ jd: "", interview: "", close: "" });
  const [from, setFrom] = useState("");
  const required = access.data?.matrix?.total ?? "";
  const sum = milli(w.jd || "0") + milli(w.interview || "0") + milli(w.close || "0");
  const negative = [w.jd, w.interview, w.close].some((v) => Number(v) < 0);
  const totalOk = required !== "" && sum === milli(required);
  const save = useMutation({
    mutationFn: () => hiringApi.saveMatrix({ jd_weight: w.jd, interview_weight: w.interview, close_weight: w.close, effective_from: from }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["hiring-matrix"] }); qc.invalidateQueries({ queryKey: ["hiring-access"] }); setW({ jd: "", interview: "", close: "" }); },
  });
  const canEdit = matrix.data?.can_edit;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">H10 hiring matrix</Typography>
      <ApiErrorAlert error={matrix.error ?? save.error} />
      {access.data && (
        <Typography color="text.secondary">
          H10 carries {required} of the {access.data.hr_kra_maximum}-point HR scorecard, split across the three stages below.
        </Typography>
      )}
      {matrix.data && !canEdit && <Alert severity="info">Read-only. Only Admin can create a new matrix version.</Alert>}
      <Paper sx={{ p: 2 }}>
        <Table size="small" aria-label="Matrix versions">
          <TableHead><TableRow><TableCell>Version</TableCell><TableCell>Effective from</TableCell><TableCell>Prepare JD</TableCell><TableCell>Conduct Interview</TableCell><TableCell>Close Position</TableCell><TableCell>Total</TableCell><TableCell>Used by requirements</TableCell></TableRow></TableHead>
          <TableBody>
            {matrix.data?.versions.map((v) => (
              <TableRow key={v.id} selected={v.id === matrix.data.current_id}>
                <TableCell>v{v.version}{v.id === matrix.data.current_id ? " (current)" : ""}</TableCell><TableCell>{v.effective_from}</TableCell>
                <TableCell>{v.jd_weight}</TableCell><TableCell>{v.interview_weight}</TableCell><TableCell>{v.close_weight}</TableCell><TableCell>{v.total}</TableCell>
                <TableCell>{v.in_use ? "Yes" : "No"}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Paper>
      {canEdit && (
        <Paper sx={{ p: 2 }}>
          <Stack spacing={2}>
            <Typography variant="h3" component="h2">New version</Typography>
            <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
              <TextField size="small" type="number" label="Prepare JD" value={w.jd} onChange={(e) => setW({ ...w, jd: e.target.value })} />
              <TextField size="small" type="number" label="Conduct Interview" value={w.interview} onChange={(e) => setW({ ...w, interview: e.target.value })} />
              <TextField size="small" type="number" label="Close Position" value={w.close} onChange={(e) => setW({ ...w, close: e.target.value })} />
              <TextField size="small" type="date" label="Effective from" value={from} onChange={(e) => setFrom(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
            </Stack>
            {negative && <Alert severity="error">A weight cannot be negative.</Alert>}
            {!negative && (w.jd || w.interview || w.close) && !totalOk && <Alert severity="warning">The three weights must total exactly {required} (now {(sum / 1000).toFixed(3)}).</Alert>}
            <Typography variant="body2" color="text.secondary">A new version applies only to requirements started on or after its effective date; existing requirements keep the version they started with.</Typography>
            <div><Button variant="contained" disabled={!totalOk || negative || !from || save.isPending} onClick={() => save.mutate()}>Save new version</Button></div>
          </Stack>
        </Paper>
      )}
    </Stack>
  );
}
