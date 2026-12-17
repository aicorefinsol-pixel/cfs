/** Leave Management phase 3: employee leave balances for HR and Admin (the separately registered
 * view_leave_balance permission; nothing else opens it, and Boss and reporting managers get no
 * default access). Read-only: a balance is credited - reserved - consumed (available), always the
 * sum of the append-only ledger. Nothing here posts, edits or corrects an entry; the correction of
 * consumed leave has no screen until the Phase 4 consumption workflow exists. */
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, List, ListItem, ListItemText, MenuItem, Stack,
  Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useLeaveTypes } from "./api";
import { useBalances, useLedgerEntries, useLedgerEntry, type Balance } from "./ledgerApi";

const SOURCE_LABEL: Record<string, string> = {
  ENTITLEMENT: "Verified entitlement", LEAVE_REQUEST: "Leave request", ADMIN_CORRECTION: "Admin correction",
};

function EntryDetail({ id, onClose }: { id: number | null; onClose: () => void }) {
  const detail = useLedgerEntry(id);
  const e = detail.data;
  return (
    <Dialog open={id !== null} onClose={onClose} fullWidth maxWidth="md" aria-labelledby="ledger-entry-title">
      <DialogTitle id="ledger-entry-title">Ledger entry {id}</DialogTitle>
      <DialogContent>
        <ApiErrorAlert error={detail.error} />
        {e && (
          <Stack spacing={1}>
            <Typography><strong>{e.label}</strong>: {e.days} day(s), effective {e.effective_date}, leave year {e.year_start} to {e.year_end}</Typography>
            <Typography>Source: {SOURCE_LABEL[e.source_type] ?? e.source_type} #{e.source_id}{e.entitlement ? `, entitlement ${e.entitlement}` : ""}{e.reference_entry ? `, refers to entry ${e.reference_entry}` : ""}</Typography>
            {e.policy_version_number !== null && <Typography>Policy version {e.policy_version_number} (digest {e.policy_digest.slice(0, 12)}…)</Typography>}
            <Typography>Posted by {e.created_by_name ?? "unknown"} on <DateTimeText value={e.created_at} />{e.verified_by_name ? `; independently verified by ${e.verified_by_name}` : ""}</Typography>
            {e.reason && <Typography>Reason: {e.reason}</Typography>}
            {e.evidence && <Typography>Evidence: {e.evidence}</Typography>}
            <Typography variant="caption" color="text.secondary">Idempotency key {e.idempotency_key}; entry digest {e.entry_digest}</Typography>
            <Typography variant="subtitle2" component="h3">Audit trail</Typography>
            <List aria-label="Audit trail" dense>
              {e.audit.map((a) => (
                <ListItem key={a.id} disableGutters>
                  <ListItemText primary={a.action} secondary={<><DateTimeText value={a.occurred_at} />{a.actor && ` · ${a.actor}`}</>} />
                </ListItem>
              ))}
            </List>
          </Stack>
        )}
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

function BucketLedger({ bucket, onClose }: { bucket: Balance | null; onClose: () => void }) {
  const [entryId, setEntryId] = useState<number | null>(null);
  const entries = useLedgerEntries(
    { employee: String(bucket?.employee ?? ""), leave_type: bucket?.leave_type, year_start: bucket?.year_start },
    bucket !== null,
  );
  return (
    <Dialog open={bucket !== null} onClose={onClose} fullWidth maxWidth="md" aria-labelledby="bucket-ledger-title">
      <DialogTitle id="bucket-ledger-title">
        Ledger: {bucket?.employee_name}, {bucket?.leave_type}, leave year {bucket?.year_start} to {bucket?.year_end}
      </DialogTitle>
      <DialogContent>
        <ApiErrorAlert error={entries.error} />
        <Table size="small" aria-label="Ledger entries">
          <TableHead>
            <TableRow><TableCell>Entry</TableCell><TableCell>Days</TableCell><TableCell>Effective</TableCell><TableCell>Source</TableCell><TableCell>Posted by</TableCell><TableCell /></TableRow>
          </TableHead>
          <TableBody>
            {(entries.data ?? []).map((e) => (
              <TableRow key={e.id}>
                <TableCell>{e.label}</TableCell><TableCell>{e.days}</TableCell><TableCell>{e.effective_date}</TableCell>
                <TableCell>{SOURCE_LABEL[e.source_type] ?? e.source_type}</TableCell><TableCell>{e.created_by_name ?? "-"}</TableCell>
                <TableCell><Button size="small" aria-label={`Details of entry ${e.id}`} onClick={() => setEntryId(e.id)}>Details</Button></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        <EntryDetail id={entryId} onClose={() => setEntryId(null)} />
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

export function BalancesPage() {
  const types = useLeaveTypes();
  const [leaveType, setLeaveType] = useState("");
  const [yearStart, setYearStart] = useState("");
  const [open, setOpen] = useState<Balance | null>(null);
  const balances = useBalances({ leave_type: leaveType || undefined, year_start: yearStart || undefined });
  const rows = balances.data ?? [];
  return (
    <Stack spacing={3} component="section" aria-label="Leave balances">
      <Typography variant="h2" component="h1">Leave balances</Typography>
      <Typography color="text.secondary">
        A balance is what was credited, less what is reserved for approved leave and what has been taken. It is always the sum of the
        append-only ledger: nothing is stored, overwritten or reset. Monthly accrual, expiry and carry-forward are not posted yet.
      </Typography>
      <ApiErrorAlert error={balances.error} />
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField select size="small" label="Leave type" value={leaveType} onChange={(e) => setLeaveType(e.target.value)} sx={{ minWidth: 200 }}>
          <MenuItem value="">All</MenuItem>
          {(types.data ?? []).filter((t) => t.generates_balance).map((t) => <MenuItem key={t.code} value={t.code}>{t.code} - {t.name}</MenuItem>)}
        </TextField>
        <TextField size="small" type="date" label="Leave year starts" value={yearStart} onChange={(e) => setYearStart(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
      </Stack>
      {!balances.isLoading && rows.length === 0 && <Alert severity="info">No ledger entries to show yet.</Alert>}
      {rows.length > 0 && (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small" aria-label="Balances">
            <TableHead>
              <TableRow>
                <TableCell>Employee</TableCell><TableCell>Leave type</TableCell><TableCell>Leave year</TableCell><TableCell>Credited</TableCell>
                <TableCell>Reserved</TableCell><TableCell>Consumed</TableCell><TableCell>Available</TableCell><TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((b) => (
                <TableRow key={`${b.employee}-${b.leave_type}-${b.year_start}`}>
                  <TableCell>{b.employee_name}{b.employee_code ? ` (${b.employee_code})` : ""}</TableCell>
                  <TableCell>{b.leave_type}</TableCell>
                  <TableCell>{b.year_start} to {b.year_end}</TableCell>
                  <TableCell>{b.credited}</TableCell><TableCell>{b.reserved}</TableCell><TableCell>{b.consumed}</TableCell>
                  <TableCell><strong>{b.available}</strong></TableCell>
                  <TableCell><Button size="small" aria-label={`Ledger of ${b.employee_name} ${b.leave_type}`} onClick={() => setOpen(b)}>Ledger</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
      <BucketLedger bucket={open} onClose={() => setOpen(null)} />
    </Stack>
  );
}
