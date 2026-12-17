import { Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Tooltip, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { crmApi } from "../../api/endpoints";
import { PERM, type TransactionRow } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { IntakeReviewQueue, MyIntakes } from "./IntakePanels";
import { TXN_STATUS_LABEL } from "./RmDashboardPages";

type Action = { row: TransactionRow; kind: "VERIFIED" | "REJECTED" | "REVERSE" | "COMMISSION" };
// The system handles Insurance processing; the submitter has nothing to do.
const INSURANCE_LABEL = { PROCESSING: "Insurance: Processing", VERIFIED: "Insurance: Verified", ACTION_NEEDED: "Insurance: Action Needed" };

/** RMs see their own submissions; verifiers (the MIS role, and since N4 the Operations, Insurance
 * and Loan departments for their own product buckets) verify with an evidence reference, reject,
 * reverse and record the net commission actually credited. Only VERIFIED business counts. */
export function TransactionsPage() {
  const qc = useQueryClient();
  const { hasPerm, user } = useAuth();
  // P2 (27 Oct 2026): only the verification rules decide (no role covers every bucket any more).
  const verifier = hasPerm(PERM.deptVerifyTransactions);
  // N4: act only on rows of a bucket this user may verify (the server refuses the others).
  const buckets = user?.transaction_verify_buckets ?? [];
  const canAct = (t: TransactionRow) => buckets.includes(t.kpi_bucket);
  const [page, setPage] = useState(0);
  const [status, setStatus] = useState(verifier ? "SUBMITTED" : "");
  const [action, setAction] = useState<Action | null>(null);
  const [text, setText] = useState("");
  const list = useQuery({ queryKey: ["crm-transactions", page, status], queryFn: () => crmApi.transactions({ page: page + 1, status }) });
  const run = useMutation({
    mutationFn: async () => {
      const { row, kind } = action!;
      if (kind === "VERIFIED") return crmApi.decideTransaction(row.id, row.version, "VERIFIED", text, "");
      if (kind === "REJECTED") return crmApi.decideTransaction(row.id, row.version, "REJECTED", "", text);
      if (kind === "REVERSE") return crmApi.reverseTransaction(row.id, row.version, text);
      return crmApi.recordCommission(row.id, row.version, text);
    },
    onSuccess: async () => {
      setAction(null); setText("");
      await qc.invalidateQueries({ queryKey: ["crm-transactions"] });
      // Refresh cached Insurance client data after a decision (no-op when the module is off).
      // Verification itself links no Insurance record.
      await qc.invalidateQueries({ queryKey: ["insurance", "clients"] });
    },
  });
  const columns: Column<TransactionRow>[] = [
    { key: "date", header: "Date", render: (t) => t.transaction_date },
    { key: "client", header: "Client", render: (t) => `${t.client_code} ${t.client_name}` },
    { key: "rm", header: "RM", render: (t) => t.rm_name },
    { key: "product", header: "Product", render: (t) => t.product_category_name },
    { key: "amount", header: "Amount", render: (t) => `₹${t.amount}${t.frequency !== "ONE_TIME" ? ` (${t.frequency.toLowerCase()}; annual ₹${t.annualized_amount})` : ""}` },
    { key: "ref", header: "Reference", render: (t) => t.external_ref },
    { key: "status", header: "Status", render: (t) => <>{TXN_STATUS_LABEL[t.status] ?? t.status}{t.evidence_ref && <Typography variant="caption" display="block">{t.evidence_ref}</Typography>}{t.insurance_status && <Typography variant="caption" display="block">{INSURANCE_LABEL[t.insurance_status]}</Typography>}</> },
    { key: "commission", header: "Commission credited", render: (t) => t.commission_credited ?? (t.commission_estimate ? `est. ${t.commission_estimate}` : "—") },
    { key: "actions", header: "", render: (t) => verifier && canAct(t) ? (
      <Stack direction="row" spacing={0.5}>
        {t.status === "SUBMITTED" && (t.verify_blocked_reason
          // P1 (27 Oct 2026): KYC gate at verification - the server refuses it too (409).
          ? <Tooltip title={t.verify_blocked_reason}><span><Button size="small" disabled>Verify</Button></span></Tooltip>
          : <Button size="small" onClick={() => setAction({ row: t, kind: "VERIFIED" })}>Verify</Button>)}
        {t.status === "SUBMITTED" && t.verify_blocked_reason && <Typography variant="caption" color="text.secondary">KYC pending</Typography>}
        {t.status === "SUBMITTED" && <Button size="small" color="warning" onClick={() => setAction({ row: t, kind: "REJECTED" })}>Reject</Button>}
        {t.status === "VERIFIED" && <Button size="small" onClick={() => setAction({ row: t, kind: "COMMISSION" })}>Commission</Button>}
        {t.status === "VERIFIED" && <Button size="small" color="warning" onClick={() => setAction({ row: t, kind: "REVERSE" })}>Reverse</Button>}
      </Stack>) : null },
  ];
  const LABEL = { VERIFIED: "Evidence reference (transaction log / RTA / insurer)", REJECTED: "Reason for rejecting", REVERSE: "Reason for the reversal", COMMISSION: "Net commission credited (₹)" };
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">Business transactions</Typography>
        <Typography color="text.secondary">Only transactions verified by MIS / Operations count for KPIs and incentives.</Typography>
      </Box>
      <TextField select size="small" label="Status" value={status} sx={{ maxWidth: 220 }} onChange={(e) => { setPage(0); setStatus(e.target.value); }}>
        <MenuItem value="">All</MenuItem>
        {["SUBMITTED", "VERIFIED", "REJECTED", "REVERSED"].map((s) => <MenuItem key={s} value={s}>{TXN_STATUS_LABEL[s] ?? s}</MenuItem>)}
      </TextField>
      {hasPerm(PERM.workOwnActivities) && <MyIntakes />}
      {verifier && <IntakeReviewQueue />}
      {list.isError && <ApiErrorAlert error={list.error} />}
      <DataTable caption="Business transactions" columns={columns} rows={list.data?.results ?? []} getRowId={(t) => t.id}
        loading={list.isLoading} total={list.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="No transactions." />
      <Dialog open={!!action} onClose={() => setAction(null)} fullWidth maxWidth="xs">
        <DialogTitle>{action?.kind === "VERIFIED" ? "Verify transaction" : action?.kind === "REJECTED" ? "Reject transaction" : action?.kind === "REVERSE" ? "Reverse transaction" : "Record commission"}</DialogTitle>
        <DialogContent>
          <TextField fullWidth sx={{ mt: 1 }} required label={action ? LABEL[action.kind] : ""} value={text} onChange={(e) => setText(e.target.value)} />
          <ApiErrorAlert error={run.error} />
        </DialogContent>
        <DialogActions><Button onClick={() => setAction(null)}>Back</Button>
          <Button variant="contained" disabled={!text.trim() || run.isPending} onClick={() => run.mutate()}>Confirm</Button></DialogActions>
      </Dialog>
    </Stack>
  );
}
