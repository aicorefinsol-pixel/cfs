/** Loan P4 panel (referral -> Loan Manager). Labels such as L09/L13/LN-22 are references printed by the
 * server for the team; this screen does not score or interpret them. */
import { Alert, Chip, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";

import { DateTimeText } from "../../components/DateTimeText";
import { ActionForm } from "./ActionForm";
import type { LoanCaseView } from "./leadHubApi";

const CH = ["CALL", "WHATSAPP", "EMAIL", "SMS", "IN_PERSON"];
const STAMP = { name: "occurred_at", label: "When it happened (blank = now)", kind: "datetime" as const };

export function LoanPanel({ id, version, loan, stage }: { id: number; version: number; loan: LoanCaseView; stage: string }) {
  const ab = loan.abilities;
  return (
    <Paper sx={{ p: 2 }} aria-label="Loan P4">
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="h3" component="h2">Loan: referral and document collection</Typography>
        <Chip size="small" label={`Bucket: ${loan.bucket}`} /><Chip size="small" variant="outlined" label={`Stage: ${stage}`} />
      </Stack>
      <Typography variant="body2">
        Referring RM: {loan.referring_rm?.full_name ?? "none (direct lead)"} · Need: {loan.loan_need || "—"} · Outstanding documents: {loan.outstanding.length}
      </Typography>
      {loan.silence_since && !loan.rm_informed_at && <Alert severity="warning" sx={{ my: 1 }}>Client silent since <DateTimeText value={loan.silence_since} />. Tell the RM the same day.</Alert>}
      {loan.file_complete_at && <Alert severity="success" sx={{ my: 1 }}>File complete <DateTimeText value={loan.file_complete_at} />; processing stage {loan.p6_stage ?? "started"}.</Alert>}
      {loan.checklist.length > 0 && (
        <Typography variant="body2" sx={{ my: 1 }}>Checklist: {loan.checklist.join(", ")}. Outstanding: {loan.outstanding.join(", ") || "none"}</Typography>
      )}
      {ab.send_checklist && <ActionForm title="Send document checklist to client and RM" leadId={id} version={version} path="loan/checklist" submitLabel="Record checklist sent" fields={[
        { name: "checklist", label: "Documents required", kind: "lines", required: true }, { name: "channel", label: "Channel", kind: "select", options: CH, required: true },
        { name: "checklist_ref", label: "Checklist reference" }, STAMP, { name: "remarks", label: "Remarks", kind: "multiline" }]} />}

{ab.record_chase && <ActionForm title="Record chase" leadId={id} version={version} path="loan/chase" fields={[
  { name: "channel", label: "Channel", kind: "select", options: CH, required: true },
  { name: "client_responded", label: "Client responded?", kind: "check" },
  { name: "received", label: "Documents received (one per line)", kind: "lines" },
  STAMP,
  { name: "remarks", label: "Remarks", kind: "multiline" }
]} />}

      {ab.inform_rm && <ActionForm title="Inform RM of client silence" leadId={id} version={version} path="loan/inform-rm" fields={[
        { name: "method", label: "Method", kind: "select", options: CH, required: true }, STAMP, { name: "remarks", label: "Remarks", kind: "multiline" }]} />}
      {ab.rm_record_documents && <ActionForm title="RM: record documents collected" leadId={id} version={version} path="loan/rm-documents" fields={[
        { name: "channel", label: "Channel", kind: "select", options: CH, required: true }, { name: "evidence_ref", label: "Evidence reference" }, STAMP, { name: "remarks", label: "Remarks", kind: "multiline" }]} />}
      {ab.confirm_complete && <ActionForm title="Confirm file complete and inform RM" leadId={id} version={version} path="loan/complete" submitLabel="Confirm complete" fields={[
        { name: "channel", label: "Channel", kind: "select", options: CH, required: true }, STAMP, { name: "remarks", label: "Remarks", kind: "multiline" }]} />}
      <Typography variant="subtitle2" sx={{ mt: 2 }}>Contact log</Typography>
      <Table size="small" aria-label="Loan contact log"><TableHead><TableRow><TableCell>When</TableCell><TableCell>Entry</TableCell><TableCell>By</TableCell><TableCell>Channel</TableCell><TableCell>Remarks</TableCell></TableRow></TableHead>
        <TableBody>
          {loan.log.map((l) => <TableRow key={l.id}><TableCell><DateTimeText value={l.occurred_at} /></TableCell><TableCell>{l.label}</TableCell><TableCell>{l.actor}</TableCell><TableCell>{l.channel}</TableCell><TableCell>{l.remarks}</TableCell></TableRow>)}
          {loan.log.length === 0 && <TableRow><TableCell colSpan={5}>No contact recorded yet.</TableCell></TableRow>}
        </TableBody></Table>
    </Paper>
  );
}
