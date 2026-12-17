/** Portfolio Package 3: escalations raised by an independent-review exception (or by having no eligible
 * reviewer). Admins resolve them with a note; the Admin never executes or reviews anything. */
import { Alert, Button, MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { portfolioChangesApi, type Escalation } from "./changesApi";
import { changesKeys } from "./changesQueries";
import { AccessGate } from "./opsShared";

function ResolveForm({ e }: { e: Escalation }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [missing, setMissing] = useState(false);
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.resolve(e.id, { version: e.version, note: note.trim() }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["portfolio-changes"] }),
  });
  return (
    <Stack spacing={1}>
      <TextField size="small" label={`Resolution note for escalation ${e.id}`} value={note} onChange={(ev) => setNote(ev.target.value)}
        error={missing && !note.trim()} helperText={missing && !note.trim() ? "A resolution note is required." : undefined} />
      <ApiErrorAlert error={run.error} />
      <Button size="small" variant="contained" disabled={run.isPending} sx={{ alignSelf: "flex-start" }}
        onClick={() => { if (!note.trim()) setMissing(true); else run.mutate(); }}>Resolve</Button>
    </Stack>
  );
}

const REASON_LABEL: Record<string, string> = {
  NO_ELIGIBLE_EXECUTOR: "No eligible Operations executor", NO_ELIGIBLE_REVIEWER: "No eligible independent reviewer",
};
const TASK_STATUS_LABEL = { PENDING: "Pending", EXECUTED: "Executed", CANCELLED: "Cancelled" } as const;

function Outcome({ e }: { e: Escalation }) {
  if (e.status === "RESOLVED") return <>Resolved by {e.resolved_by_name} — {e.resolution_note}</>;
  const noExecutor = e.kind === "EXECUTION" && e.eligible_executor_exists === false;
  if (e.can_resolve) return <ResolveForm e={e} />;
  if (noExecutor) {
    return (
      <Alert severity="info" icon={false}>
        This escalation stays open until Operations cover is restored. It cannot be resolved while no eligible Operations employee exists.
      </Alert>
    );
  }
  return (
    <Alert severity="info" icon={false}>
      You cannot resolve this escalation.{!e.eligible_admin_exists && " No eligible Admin exists to resolve it."}
    </Alert>
  );
}

function List() {
  const [status, setStatus] = useState("OPEN");
  const query = useQuery({ queryKey: changesKeys.escalations(status), queryFn: () => portfolioChangesApi.escalations(status) });
  const rows = query.data?.results ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Escalations</Typography>
      <TextField select size="small" label="Escalation status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ maxWidth: 220 }}>
        <MenuItem value="OPEN">Open</MenuItem><MenuItem value="RESOLVED">Resolved</MenuItem>
      </TextField>
      <ApiErrorAlert error={query.error} />
      {query.isPending && <Typography>Loading…</Typography>}
      {query.data && rows.length === 0 && <Alert severity="info">No escalations in this list.</Alert>}
      {rows.length > 0 && (
        <Table size="small" aria-label="Escalations">
          <TableHead><TableRow><TableCell>Client</TableCell><TableCell>Reason</TableCell><TableCell>Opened</TableCell><TableCell>Outcome</TableCell></TableRow></TableHead>
          <TableBody>{rows.map((e) => (
            <TableRow key={e.id}>
              <TableCell>{e.client.name} <Typography component="span" variant="caption">{e.client.client_code}</Typography></TableCell>
              <TableCell>
                {REASON_LABEL[e.reason_code] ?? e.reason_code.replace(/_/g, " ").toLowerCase()}
                {e.kind === "EXECUTION" && e.task_status === "PENDING" && (
                  <Typography variant="body2" color="text.secondary">
                    Task #{e.task_id} is still pending. It stays pending until an eligible Operations employee executes it; the Admin cannot execute, claim or assign it.
                  </Typography>
                )}
                {e.task_status && <Typography variant="caption" display="block">Task status: {TASK_STATUS_LABEL[e.task_status]}</Typography>}
              </TableCell>
              <TableCell>{e.opened_at.slice(0, 10)}</TableCell>
              <TableCell><Outcome e={e} /></TableCell>
            </TableRow>
          ))}</TableBody>
        </Table>
      )}
    </Stack>
  );
}

export function EscalationsPage() {
  return <AccessGate flag={(a) => a.can_handle_escalations}>{() => <List />}</AccessGate>;
}
