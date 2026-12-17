import {
  Alert, Button, Chip, Link, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText, formatBusinessDate } from "../../components/DateTimeText";
import { sourcingApi, type LoanClientStatus } from "./sourcingApi";
import { ReasonDialog } from "./workspaceShared";

export function LoanClientDetailPage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["sourcing", "loan-client", id], queryFn: () => sourcingApi.loanClient(id) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["sourcing"] });
  const [status, setStatus] = useState<LoanClientStatus | "">("");
  const [owner, setOwner] = useState("");
  const [note, setNote] = useState("");
  const [dialog, setDialog] = useState<"status" | "owner" | null>(null);
  const st = useMutation({
    mutationFn: (reason: string) => sourcingApi.loanClientStatus(id, q.data!.client.version, status as LoanClientStatus, reason),
    onSuccess: () => { setDialog(null); setStatus(""); refresh(); },
  });
  const ow = useMutation({
    mutationFn: (reason: string) => sourcingApi.loanClientOwner(id, q.data!.client.version, Number(owner), reason),
    onSuccess: () => { setDialog(null); setOwner(""); refresh(); },
  });
  const nt = useMutation({ mutationFn: () => sourcingApi.loanClientNote(id, note.trim()), onSuccess: () => { setNote(""); refresh(); } });
  if (q.isPending) return <Typography>Loading…</Typography>;
  if (q.error || !q.data) return <><ApiErrorAlert error={q.error} /><Button component={RouterLink} to="/loan-clients">Back to Loan clients</Button></>;
  const { client: c, loans, history, owners, abilities } = q.data;
  return (
    <Stack spacing={2}>
      <Button component={RouterLink} to="/loan-clients" sx={{ alignSelf: "flex-start" }}>← Loan clients</Button>
      <Paper sx={{ p: 2 }} aria-labelledby="lc-title">
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Typography id="lc-title" variant="h2" component="h1">{c.name}</Typography>
          <Chip label={c.client_code} /><Chip color={c.status === "ACTIVE" ? "success" : "default"} label={c.status_label} />
        </Stack>
        <Typography variant="body2" sx={{ mt: 1 }}>Mobile {c.mobile}{c.email ? ` · ${c.email}` : ""}</Typography>
        <Typography variant="body2">Client owner (Loan processing employee): <strong>{c.owner?.full_name ?? "—"}</strong></Typography>
        <Typography variant="body2">Source employee (KPI credit): <strong>{c.source_employee?.full_name ?? "None (created by an Admin)"}</strong></Typography>
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ mt: 2 }}>
          {abilities.can_set_status && (
            <>
              <TextField select size="small" label="Change status" value={status} sx={{ minWidth: 170 }} onChange={(e) => setStatus(e.target.value as LoanClientStatus)}>
                {(["ACTIVE", "CLOSED", "INACTIVE"] as const).filter((s) => s !== c.status).map((s) => <MenuItem key={s} value={s}>{s.charAt(0) + s.slice(1).toLowerCase()}</MenuItem>)}
              </TextField>
              <Button variant="outlined" disabled={!status} onClick={() => setDialog("status")}>Update status</Button>
            </>
          )}
          {abilities.can_change_owner && (
            <>
              <TextField select size="small" label="Change owner" value={owner} sx={{ minWidth: 200 }} onChange={(e) => setOwner(e.target.value)}>
                {owners.filter((o) => o.id !== c.owner?.id).map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.full_name}</MenuItem>)}
              </TextField>
              <Button variant="outlined" disabled={!owner} onClick={() => setDialog("owner")}>Change owner</Button>
            </>
          )}
        </Stack>
        <ApiErrorAlert error={st.error ?? ow.error} />
      </Paper>

      <Paper sx={{ p: 2 }} aria-labelledby="loans-title">
        <Typography id="loans-title" variant="h3" component="h2">Loans</Typography>
        <Table size="small" aria-label="Loans">
          <TableHead><TableRow><TableCell>Reference</TableCell><TableCell>Disbursed on</TableCell><TableCell>Amount</TableCell><TableCell>Type</TableCell><TableCell>Evidence</TableCell><TableCell>CRM txn</TableCell><TableCell>Prospect</TableCell></TableRow></TableHead>
          <TableBody>
            {loans.map((l) => (
              <TableRow key={l.id}>
                <TableCell>{l.reference}</TableCell><TableCell>{formatBusinessDate(l.event_date)}</TableCell>
                <TableCell>₹{Number(l.amount).toLocaleString("en-IN")}</TableCell><TableCell>{l.loan_type}</TableCell>
                <TableCell>{l.proof_ref}</TableCell><TableCell>{l.crm_transaction ?? "—"}</TableCell>
                <TableCell><Link component={RouterLink} to={`/sourcing/${l.prospect}`}>Open prospect</Link></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Paper>

      <Paper sx={{ p: 2 }} aria-labelledby="lh-title">
        <Typography id="lh-title" variant="h3" component="h2">History</Typography>
        {abilities.can_note && (
          <Stack direction="row" spacing={1} sx={{ my: 1.5 }}>
            <TextField size="small" fullWidth label="Add a note" value={note} onChange={(e) => setNote(e.target.value)} />
            <Button variant="contained" disabled={!note.trim() || nt.isPending} onClick={() => nt.mutate()}>Add note</Button>
          </Stack>
        )}
        <ApiErrorAlert error={nt.error} />
        <ol aria-label="Loan client history">
          {history.map((h) => (
            <li key={h.id}><Typography variant="body2"><DateTimeText value={h.created_at} /> · <strong>{h.action}</strong> · {h.actor_name ?? "system"}{h.note ? ` — ${h.note}` : ""}</Typography></li>
          ))}
          {history.length === 0 && <li><Alert severity="info">No history yet.</Alert></li>}
        </ol>
      </Paper>
      {dialog === "status" && (
        <ReasonDialog title="Change Loan client status" label="Reason" confirm="Update" pending={st.isPending} error={st.error}
          onClose={() => setDialog(null)} onConfirm={(r) => st.mutate(r)} />
      )}
      {dialog === "owner" && (
        <ReasonDialog title="Change client owner" label="Reason" confirm="Change owner" pending={ow.isPending} error={ow.error}
          onClose={() => setDialog(null)} onConfirm={(r) => ow.mutate(r)} />
      )}
    </Stack>
  );
}
