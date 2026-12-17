/** Deferred-check intake screens. A user with Digital Marketing access sees only their own
 * submissions and one of three states. Unrestricted verifiers review them: evidence first, then
 * Accept (which records and verifies the transaction) or Refuse. The server enforces every rule;
 * these panels only show what it returns. */
import { Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import type { IntakeDecisionInput, MyIntakeRow, ReviewIntakeRow } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);
const isRefused = (e: unknown) => e instanceof ApiError && e.status === 403;
const STATUS_LABEL: Record<string, string> = { PENDING: "Waiting for review", ACCEPTED: "Accepted", NOT_ACCEPTED: "Not accepted" };
const REFUSAL_LABEL: Record<string, string> = {
  REVIEWER_REFUSED: "Refused by the reviewer",
  DUPLICATE_REFERENCE: "This reference is already recorded for this product. Nothing was created or changed.",
};

/** The signed-in user's own submissions. Nothing is shown when there are none. */
export function MyIntakes() {
  const [page, setPage] = useState(0);
  const list = useQuery({ queryKey: ["crm-intakes-mine", page], queryFn: () => crmApi.myIntakes(page + 1) });
  if (list.isError) return <ApiErrorAlert error={list.error} />;
  if (!list.data?.count) return null;
  const columns: Column<MyIntakeRow>[] = [
    { key: "date", header: "Date", render: (r) => r.transaction_date },
    { key: "client", header: "Client", render: (r) => r.client_code },
    { key: "product", header: "Product", render: (r) => r.product_category_name },
    { key: "amount", header: "Amount", render: (r) => `₹${r.amount}` },
    { key: "ref", header: "Reference", render: (r) => r.external_ref },
    { key: "state", header: "Status", render: (r) => r.state_label },
  ];
  return (
    <Box component="section" aria-label="My submissions for verification">
      <Typography variant="h3" component="h2">My submissions for verification</Typography>
      <Typography color="text.secondary">These are not transactions yet. Only accepted business counts.</Typography>
      <DataTable caption="My submissions for verification" columns={columns} rows={list.data.results} getRowId={(r) => r.id}
        loading={list.isFetching} total={list.data.count} page={page} onPageChange={setPage} emptyMessage="No submissions." />
    </Box>
  );
}

/** The review queue. The server refuses everyone who may not review; then nothing is shown. */
export function IntakeReviewQueue() {
  const [page, setPage] = useState(0);
  const [status, setStatus] = useState("PENDING");
  const [selected, setSelected] = useState<ReviewIntakeRow | null>(null);
  const [outcome, setOutcome] = useState<ReviewIntakeRow | null>(null);
  const list = useQuery({ queryKey: ["crm-intake-review", page, status], queryFn: () => crmApi.intakeReviews({ page: page + 1, status }), retry: false });
  if (isRefused(list.error)) return null;
  const columns: Column<ReviewIntakeRow>[] = [
    { key: "date", header: "Date", render: (r) => r.transaction_date },
    { key: "client", header: "Client", render: (r) => `${r.client_code} ${r.client_name}` },
    { key: "rm", header: "RM", render: (r) => r.rm_name },
    { key: "product", header: "Product", render: (r) => r.product_category_name },
    { key: "amount", header: "Amount", render: (r) => `₹${r.amount}` },
    { key: "ref", header: "Reference", render: (r) => r.external_ref },
    { key: "status", header: "Status", render: (r) => STATUS_LABEL[r.status] ?? r.status },
    { key: "actions", header: "", render: (r) => <Button size="small" onClick={() => setSelected(r)}>{r.status === "PENDING" ? "Review" : "View"}</Button> },
  ];
  return (
    <Box component="section" aria-label="Submissions to review">
      <Stack spacing={1}>
        <Typography variant="h3" component="h2">Submissions to review</Typography>
        <Typography color="text.secondary">Check the evidence and that the business is genuine before accepting. Accepting records and verifies the transaction.</Typography>
        <TextField select size="small" label="Review status" value={status} sx={{ maxWidth: 220 }} onChange={(e) => { setPage(0); setStatus(e.target.value); }}>
          {["PENDING", "ACCEPTED", "NOT_ACCEPTED", "ALL"].map((s) => <MenuItem key={s} value={s}>{STATUS_LABEL[s] ?? "All"}</MenuItem>)}
        </TextField>
        {outcome && (
          <Alert severity={outcome.status === "ACCEPTED" ? "success" : "info"} onClose={() => setOutcome(null)}>
            {outcome.status === "ACCEPTED" ? "Accepted: the transaction is recorded and verified." : `Not accepted. ${REFUSAL_LABEL[outcome.refusal_code] ?? ""}`}
          </Alert>
        )}
        {list.isError && <ApiErrorAlert error={list.error} />}
        <DataTable caption="Submissions to review" columns={columns} rows={list.data?.results ?? []} getRowId={(r) => r.id}
          loading={list.isLoading} total={list.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="Nothing to review." />
      </Stack>
      {selected && <ReviewDialog row={selected} onClose={() => setSelected(null)} onDecided={(r) => { setSelected(null); setOutcome(r); }} />}
    </Box>
  );
}

function ReviewDialog({ row, onClose, onDecided }: { row: ReviewIntakeRow; onClose: () => void; onDecided: (r: ReviewIntakeRow) => void }) {
  const qc = useQueryClient();
  const [checked, setChecked] = useState(false);
  const [evidence, setEvidence] = useState("");
  const [note, setNote] = useState("");
  const decide = useMutation({
    mutationFn: (decision: IntakeDecisionInput["decision"]) =>
      crmApi.decideIntake(row.id, { version: row.version, decision, evidence_checked: checked, evidence_ref: evidence, note }),
    onSuccess: async (result) => {
      await qc.invalidateQueries({ queryKey: ["crm-intake-review"] });
      await qc.invalidateQueries({ queryKey: ["crm-transactions"] });
      // Refresh cached Insurance data. Accepting links no Insurance record.
      await qc.invalidateQueries({ queryKey: ["insurance", "clients"] });
      onDecided(result);
    },
  });
  const pending = row.status === "PENDING";
  const facts: [string, string][] = [
    ["Client", `${row.client_code} ${row.client_name} (KYC ${row.client_kyc_status})`],
    ["Credited RM", row.rm_name],
    ["Submitted by", `${row.submitted_by_name} on ${row.submitted_at.slice(0, 10)}`],
    ["Product", row.product_category_name],
    ["Transaction date", row.transaction_date],
    ["Amount", `₹${row.amount} (${row.frequency.replace("_", " ").toLowerCase()}; annual ₹${row.annualized_amount})`],
    ["Reference", row.external_ref],
    ["Description", row.description || "—"],
    ["Commission estimate", row.commission_estimate ?? "—"],
  ];
  if (!pending) {
    facts.push(
      ["Outcome", `${STATUS_LABEL[row.status] ?? row.status}${row.refusal_code ? ` — ${REFUSAL_LABEL[row.refusal_code] ?? row.refusal_code}` : ""}`],
      ["Decided by", row.decided_by_name ?? "—"],
      ["Evidence reference", row.evidence_ref || "—"],
      ["Reviewer note", row.reviewer_note || "—"],
    );
  }
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{pending ? "Review submission" : "Reviewed submission"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Box component="dl" sx={{ display: "grid", gridTemplateColumns: "max-content 1fr", columnGap: 2, rowGap: 0.5, m: 0 }}>
            {facts.map(([term, value]) => [
              <Typography key={`${term}-t`} component="dt" variant="body2" color="text.secondary">{term}</Typography>,
              <Typography key={`${term}-d`} component="dd" variant="body2" sx={{ m: 0 }}>{value}</Typography>,
            ])}
          </Box>
          {pending && (<>
            {row.accept_blocked_reason && <Alert severity="warning">{row.accept_blocked_reason}</Alert>}
            <FormControlLabel control={<Checkbox checked={checked} onChange={(e) => setChecked(e.target.checked)} />}
              label="I checked the supporting evidence and this business is genuine" />
            {fieldErr(decide.error, "evidence_checked") && <Typography variant="caption" color="error">{fieldErr(decide.error, "evidence_checked")}</Typography>}
            <TextField label="Evidence reference (transaction log / RTA / insurer)" value={evidence} onChange={(e) => setEvidence(e.target.value)}
              error={!!fieldErr(decide.error, "evidence_ref")} helperText={fieldErr(decide.error, "evidence_ref") ?? "Required to accept."} />
            <TextField label="Reviewer note (not shown to the submitter)" multiline value={note} onChange={(e) => setNote(e.target.value)}
              error={!!fieldErr(decide.error, "note")} helperText={fieldErr(decide.error, "note") ?? "Required to refuse."} />
            <ApiErrorAlert error={decide.error} />
          </>)}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Back</Button>
        {pending && <Button color="warning" disabled={decide.isPending || !note.trim()} onClick={() => decide.mutate("REFUSE")}>Refuse</Button>}
        {pending && <Button variant="contained" disabled={decide.isPending || !checked || !evidence.trim() || !!row.accept_blocked_reason}
          onClick={() => decide.mutate("ACCEPT")}>Accept and verify</Button>}
      </DialogActions>
    </Dialog>
  );
}

/** For whoever manages the verification rules: warns when no unrestricted reviewer exists for a
 * product, so waiting submissions are not silently stuck. Hidden if the server refuses. */
export function IntakeStaffingNotice() {
  const staffing = useQuery({ queryKey: ["crm-intake-staffing"], queryFn: crmApi.intakeStaffing, retry: false });
  const uncovered = Array.isArray(staffing.data) ? staffing.data.filter((r) => r.eligible_reviewers === 0) : [];
  if (uncovered.length === 0) return null;
  const waiting = uncovered.reduce((sum, r) => sum + r.pending, 0);
  return (
    <Alert severity={waiting > 0 ? "error" : "warning"}>
      Submissions from users with Digital Marketing access cannot be reviewed for: {uncovered.map((r) => `${r.label} (${r.pending} waiting)`).join(", ")}.
      No eligible verifier without Digital Marketing access exists for these. Nothing is approved automatically.
    </Alert>
  );
}
