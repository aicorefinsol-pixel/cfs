import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import {
  useMarkPremiumInstallmentPaid,
  usePremiumInstallments,
} from "./clientPolicyQueries";
import type { PremiumInstallment } from "./clientPolicyApi";
import { formatAmount, formatDate } from "./clientPolicyLabels";

function statusFor(row: PremiumInstallment) {
  if (row.status === "PENDING" && row.is_overdue) return { label: "Overdue", color: "error" as const };
  if (row.status === "PAID") return { label: "Paid", color: "success" as const };
  if (row.status === "UNVERIFIED") return { label: "Verify payment", color: "warning" as const };
  return { label: "Pending", color: "default" as const };
}

export function PremiumInstallmentsPanel({ policyId }: { policyId: number }) {
  const schedule = usePremiumInstallments(policyId);
  const markPaid = useMarkPremiumInstallmentPaid(policyId);
  const [selected, setSelected] = useState<PremiumInstallment | null>(null);
  const [paidOn, setPaidOn] = useState("");
  const [reference, setReference] = useState("");
  const [notes, setNotes] = useState("");
  const error = markPaid.error;

  const openPayment = (row: PremiumInstallment) => {
    markPaid.reset();
    setSelected(row);
    setPaidOn("");
    setReference("");
    setNotes("");
  };

  const closePayment = () => {
    if (markPaid.isPending) return;
    setSelected(null);
  };

  const submitPayment = () => {
    if (!selected) return;
    markPaid.mutate(
      {
        installmentId: selected.id,
        input: {
          version: selected.version,
          paid_on: paidOn || null,
          payment_reference: reference.trim(),
          notes: notes.trim(),
        },
      },
      { onSuccess: () => setSelected(null) },
    );
  };

  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Box>
          <Typography variant="h3" component="h2">Premium instalment schedule</Typography>
          <Typography color="text.secondary" variant="body2">
            Frequency-based premium payments during this policy term. Policy expiry renewal is tracked separately.
          </Typography>
        </Box>

        {schedule.isLoading && <Typography color="text.secondary">Loading instalments…</Typography>}
        {schedule.isError && <ApiErrorAlert error={schedule.error} />}

        {schedule.data && (
          <>
            <Stack direction={{ xs: "column", sm: "row" }} spacing={2} useFlexGap flexWrap="wrap">
              <Box>
                <Typography variant="caption" color="text.secondary">Scheduled instalments</Typography>
                <Typography variant="h5">{schedule.data.total_installments}</Typography>
              </Box>
              <Box>
                <Typography variant="caption" color="text.secondary">Paid</Typography>
                <Typography variant="h5">{schedule.data.paid_count} · {formatAmount(schedule.data.paid_total)}</Typography>
              </Box>
              <Box>
                <Typography variant="caption" color="text.secondary">Pending</Typography>
                <Typography variant="h5">{schedule.data.pending_count} · {formatAmount(schedule.data.due_total)}</Typography>
              </Box>
              <Box>
                <Typography variant="caption" color="text.secondary">Needs verification</Typography>
                <Typography variant="h5">{schedule.data.unverified_count} · {formatAmount(schedule.data.unverified_total)}</Typography>
              </Box>
            </Stack>

            {schedule.data.unverified_count > 0 && (
              <Alert severity="warning">
                Older due instalments are marked “Verify payment”. Confirm the payment against receipts or insurer records before marking them paid.
              </Alert>
            )}

            {schedule.data.installments.length === 0 ? (
              <Alert severity="info">
                No instalment schedule is available for this term yet. Existing policies can be backfilled with the premium-installments management command.
              </Alert>
            ) : (
              <TableContainer sx={{ overflowX: "auto" }}>
                <Table size="small" aria-label="Premium instalment schedule">
                  <TableHead>
                    <TableRow>
                      <TableCell>#</TableCell>
                      <TableCell>Due date</TableCell>
                      <TableCell align="right">Amount</TableCell>
                      <TableCell>Status</TableCell>
                      <TableCell>Paid on</TableCell>
                      <TableCell>Payment reference</TableCell>
                      <TableCell>Recorded by</TableCell>
                      <TableCell align="right">Action</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {schedule.data.installments.map((row) => {
                      const state = statusFor(row);
                      return (
                        <TableRow key={row.id}>
                          <TableCell>{row.sequence}</TableCell>
                          <TableCell>{formatDate(row.due_date)}</TableCell>
                          <TableCell align="right">{formatAmount(row.amount_due)}</TableCell>
                          <TableCell><Chip size="small" label={state.label} color={state.color} variant={state.color === "default" ? "outlined" : "filled"} /></TableCell>
                          <TableCell>{formatDate(row.paid_on)}</TableCell>
                          <TableCell>{row.payment_reference || "—"}</TableCell>
                          <TableCell>{row.paid_by_name || "—"}</TableCell>
                          <TableCell align="right">
                            {(row.status === "PENDING" || row.status === "UNVERIFIED") && (
                              <Button size="small" onClick={() => openPayment(row)}>
                                {row.status === "UNVERIFIED" ? "Verify paid" : "Mark paid"}
                              </Button>
                            )}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
          </>
        )}
      </Stack>

      <Dialog open={!!selected} onClose={closePayment} fullWidth maxWidth="sm">
        <DialogTitle>{selected?.status === "UNVERIFIED" ? "Verify premium payment" : "Record premium payment"}</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            {selected && (
              <Alert severity="info">
                Instalment #{selected.sequence}: {formatAmount(selected.amount_due)}, due {formatDate(selected.due_date)}.
                {selected.status === "UNVERIFIED" ? " Please confirm this historical payment from reliable evidence." : ""}
              </Alert>
            )}
            <TextField
              type="date"
              label="Payment received on"
              required={selected?.status === "UNVERIFIED"}
              value={paidOn}
              onChange={(event) => setPaidOn(event.target.value)}
              slotProps={{ inputLabel: { shrink: true } }}
              helperText={selected?.status === "UNVERIFIED"
                ? "Required for historical payment verification."
                : "Leave blank to record today's date (IST)."}
            />
            <TextField
              label="Receipt / transaction reference"
              required={selected?.status === "UNVERIFIED" && !notes.trim()}
              value={reference}
              onChange={(event) => setReference(event.target.value)}
              inputProps={{ maxLength: 120 }}
            />
            <TextField
              label="Notes"
              required={selected?.status === "UNVERIFIED" && !reference.trim()}
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              multiline
              minRows={2}
              inputProps={{ maxLength: 1000 }}
            />
            {error && <ApiErrorAlert error={error} />}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={closePayment} disabled={markPaid.isPending}>Cancel</Button>
          <Button variant="contained" onClick={submitPayment} disabled={markPaid.isPending || !selected}>
            {markPaid.isPending ? "Saving…" : "Confirm payment"}
          </Button>
        </DialogActions>
      </Dialog>
    </Paper>
  );
}
