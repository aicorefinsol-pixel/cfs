/** Link an existing CRM transaction to the lead (never creates one). Credit follows only after verification. */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useDebounced } from "../insurance/ClientPolicyShared";
import { sourcingApi, type SourcedProspect } from "./sourcingApi";

const KEY = ["sourcing"] as const;

export type LinkTarget = Pick<SourcedProspect, "id" | "version" | "name" | "product" | "source_employee" | "transaction">;

export function LinkTransactionDialog({ p, onClose }: { p: LinkTarget; onClose: () => void }) {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const search = useDebounced(q.trim());
  const [picked, setPicked] = useState<number | null>(p.transaction);
  const list = useQuery({
    queryKey: [...KEY, "candidates", p.id, search], queryFn: () => sourcingApi.transactionCandidates(p.id, search),
  });
  const link = useMutation({
    mutationFn: (txn: number) => sourcingApi.linkTransaction(p.id, p.version, txn),
    onSuccess: () => { qc.invalidateQueries({ queryKey: KEY }); qc.invalidateQueries({ queryKey: ["leadhub"] }); onClose(); },
  });
  const rows = list.data ?? [];
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="src-link">
      <DialogTitle id="src-link">Link the CRM transaction for {p.name}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Alert severity="info">
            Only existing {p.product} transactions that are not rejected, reversed or linked to another prospect are listed. The credit is
            {p.source_employee ? `given to ${p.source_employee.full_name} only after the transaction is verified` : "not given to anyone: an Admin created this lead, so it carries no sourcing credit"}.
          </Alert>
          <TextField size="small" label="Search client name, client code or reference" value={q} onChange={(e) => setQ(e.target.value)} />
          <ApiErrorAlert error={list.error ?? link.error} />
          <Table size="small" aria-label="Transaction candidates">
            <TableHead>
              <TableRow><TableCell /><TableCell>Client</TableCell><TableCell>Product</TableCell><TableCell>Date</TableCell>
                <TableCell>Amount (₹)</TableCell><TableCell>Reference</TableCell><TableCell>RM</TableCell><TableCell>Status</TableCell></TableRow>
            </TableHead>
            <TableBody>
              {rows.map((t) => (
                <TableRow key={t.id} hover selected={picked === t.id} onClick={() => setPicked(t.id)} sx={{ cursor: "pointer" }}>
                  <TableCell><input type="radio" name="txn" aria-label={`Select transaction ${t.id}`} checked={picked === t.id} onChange={() => setPicked(t.id)} /></TableCell>
                  <TableCell>{t.client_name}<br /><Typography variant="caption">{t.client_code}</Typography></TableCell>
                  <TableCell>{t.product_category_name}</TableCell>
                  <TableCell>{t.transaction_date}</TableCell>
                  <TableCell>{t.amount}</TableCell>
                  <TableCell>{t.external_ref || "—"}</TableCell>
                  <TableCell>{t.rm_name}</TableCell>
                  <TableCell>{t.status_label}</TableCell>
                </TableRow>
              ))}
              {!list.isLoading && rows.length === 0 && <TableRow><TableCell colSpan={8}>No matching transaction.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={picked == null || link.isPending} onClick={() => picked != null && link.mutate(picked)}>Link transaction</Button>
      </DialogActions>
    </Dialog>
  );
}
