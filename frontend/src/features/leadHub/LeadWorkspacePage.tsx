/** Unified lead workspace: one canonical lead with its SLA clocks, the product workflow (Insurance
 * quotations/payment, RM-first proposals with linked Operations requests, Loan P4) and the credits
 * recorded. Source is read-only. Timeline/calls/documents stay on the existing sourcing workspace. */
import { Alert, Chip, Divider, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { TimelineSection } from "../sourcing/WorkspaceParts";
import { useQuery } from "@tanstack/react-query";
import { Link as RouterLink, useParams } from "react-router-dom";

import { useMarkLeadRead } from "../leadInbox/leadInbox";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { ActionForm } from "./ActionForm";
import { BackToList } from "./BackToList";
import { useReturnTarget } from "./returnTo";
import { useScrollToHash } from "./useScrollToHash";
import { JourneyPanel } from "./JourneyPanel";
import { LoanPanel } from "./LoanPanel";
import { SlaClockChip } from "./SlaClockChip";
import { OverdueReasonForm, OverdueResponseForm } from "./OverdueReasonForm";
import { inr, leadHubApi, type LeadBlock } from "./leadHubApi";

const CH = ["CALL", "WHATSAPP", "EMAIL", "SMS", "IN_PERSON"];
const PRODUCTS = ["SIP", "LUMPSUM", "INSURANCE", "LOAN"];

export function LeadWorkspacePage() {
  const pid = Number(useParams().id);
  const back = useReturnTarget();
  const q = useQuery({ queryKey: ["leadhub", "ws", pid], queryFn: () => leadHubApi.workspace(pid), enabled: Number.isFinite(pid), refetchInterval: 30000 });
  useMarkLeadRead("business", pid, Boolean(q.data));
  useScrollToHash(!q.isPending);
  if (q.isPending) return <Typography>Loading…</Typography>;
  if (q.error || !q.data) return <><ApiErrorAlert error={q.error} /><BackToList label="Back" /></>;
  const { lead, version, id, info, business_transactions: txns, credit, insurance_record: insRecord } = q.data;
  const ab = lead.abilities;
  const roleLabel: Record<LeadBlock["role_of_viewer"], string> = { admin: "Admin", source: "You sourced this lead", rm: "You are the RM", processor: "You are processing this lead", viewer: "View only" };
  return (
    <Stack spacing={2}>
      <BackToList />
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="h2" component="h1">{lead.lead_no} · {info.name}</Typography>
        <Chip label={info.stage} size="small" /><Chip label={lead.workflow} size="small" variant="outlined" />
        <Chip label={roleLabel[lead.role_of_viewer]} size="small" color="primary" variant="outlined" />
      </Stack>
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">Ownership</Typography>
        <Typography variant="body2">Assigned RM: {lead.assigned_rm?.full_name ?? "—"} · Origin: {lead.origin}
          {lead.existing_client ? ` · Existing client ${lead.existing_client.name} (${lead.existing_client.code})` : ""}
          {lead.parent ? ` · Request raised from ${lead.parent.lead_no}` : ""}</Typography>
        <Typography variant="caption">The source employee is fixed when the lead is submitted and cannot be changed here.</Typography>
      </Paper>
      {lead.journey && <JourneyPanel journey={lead.journey} leadId={id} />}
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">Service-level clocks</Typography>
        {lead.slas.length === 0 && <Typography variant="body2">No clock is running on this lead.</Typography>}
        <Stack spacing={0.5} sx={{ mt: 1 }}>
          {lead.slas.map((s) => (
            <Stack key={s.id} direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
              <SlaClockChip sla={s} />
              <Typography variant="caption">Responsible: {s.responsible?.full_name ?? "unassigned"}</Typography>
              {s.reason && <Typography variant="caption">Reason: {s.reason.text}{s.review ? ` (${s.review.status.replace("_", " ").toLowerCase()})` : ""}</Typography>}
            </Stack>
          ))}
        </Stack>
        {lead.slas.filter((s) => s.reason_required && ab.can_submit_overdue_reason).map((s) => (
          <OverdueReasonForm key={s.id} sla={s} />
        ))}
        {lead.slas.filter((s) => (s.review?.status === "REJECTED" || s.review?.status === "CLARIFICATION_REQUIRED") && ab.can_submit_overdue_reason).map((s) => (
          <OverdueResponseForm key={`resp-${s.id}`} sla={s} />
        ))}
      </Paper>

      {lead.workflow === "INS_V2" && <InsurancePanel id={id} version={version} lead={lead} />}
      {lead.workflow === "RM_FIRST" && <RmFirstPanel id={id} version={version} lead={lead} />}
      {lead.workflow === "OPS_REQUEST" && <OpsPanel id={id} version={version} lead={lead} />}
      {lead.loan && <LoanPanel id={id} version={version} loan={lead.loan} stage={info.stage} />}

      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">Business transactions and conversion</Typography>
        <Typography variant="body2">
          {insRecord ? "Insurance record linked to this lead. " : ""}
          {credit ? `Source credit: ${inr(credit.amount)} (${credit.state.toLowerCase()}).` : "No source credit yet: credit follows verified business only."}
        </Typography>
        <Table size="small" aria-label="Business transactions"><TableHead><TableRow><TableCell>Reference</TableCell><TableCell>Product</TableCell><TableCell>Date</TableCell><TableCell>Amount</TableCell><TableCell>Status</TableCell></TableRow></TableHead>
          <TableBody>
            {txns.map((t) => <TableRow key={t.id}><TableCell>{t.reference}</TableCell><TableCell>{t.product}</TableCell><TableCell>{t.date}</TableCell><TableCell>{inr(t.amount)}</TableCell><TableCell>{t.status}</TableCell></TableRow>)}
            {txns.length === 0 && <TableRow><TableCell colSpan={5}>No transaction linked yet. It is recorded or linked when the business reaches its real transaction stage.</TableCell></TableRow>}
          </TableBody></Table>
      </Paper>

      {lead.requests.length > 0 && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="h3" component="h2">Linked Operations requests</Typography>
          <Table size="small" aria-label="Linked requests"><TableHead><TableRow><TableCell>Request</TableCell><TableCell>Product</TableCell><TableCell>Stage</TableCell><TableCell>Processor</TableCell></TableRow></TableHead>
            <TableBody>{lead.requests.map((r) => (
              <TableRow key={r.id}><TableCell><RouterLink to={`/business-leads/${r.id}`} state={back.state}>{r.lead_no}</RouterLink></TableCell><TableCell>{r.product}</TableCell><TableCell>{r.stage_label}</TableCell><TableCell>{r.processing_employee?.full_name ?? "—"}</TableCell></TableRow>
            ))}</TableBody></Table>
        </Paper>
      )}
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">Work credits recorded</Typography>
        <Typography variant="caption">Counts of work done; business credit is granted separately, only on verified evidence.</Typography>
        <Table size="small" aria-label="Work credits"><TableBody>
          {lead.work_credits.map((w, i) => <TableRow key={i}><TableCell>{w.employee.full_name}</TableCell><TableCell>{w.role}</TableCell><TableCell>{w.kind}</TableCell><TableCell>{w.sla_met === null ? "—" : w.sla_met ? "On time" : "Late"}</TableCell></TableRow>)}
          {lead.work_credits.length === 0 && <TableRow><TableCell>None yet.</TableCell></TableRow>}
        </TableBody></Table>
      </Paper>
      <TimelineSection id={id} version={version} status={info.status} />
    </Stack>
  );
}

function InsurancePanel({ id, version, lead }: { id: number; version: number; lead: LeadBlock }) {
  const ab = lead.abilities;
  const pending = (lead.quotations ?? []).filter((q) => q.decision === "PENDING");
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2">Insurance quotations and payment</Typography>
      <Table size="small" aria-label="Quotations"><TableHead><TableRow><TableCell>Version</TableCell><TableCell>Insurer</TableCell><TableCell>Premium</TableCell><TableCell>Prepared by</TableCell><TableCell>Quotation file</TableCell><TableCell>Decision</TableCell></TableRow></TableHead>
        <TableBody>
          {(lead.quotations ?? []).map((q) => <TableRow key={q.id}><TableCell>v{q.version_no}</TableCell><TableCell>{q.insurer}</TableCell><TableCell>{inr(q.premium)}</TableCell><TableCell>{q.prepared_by}</TableCell><TableCell>{q.attachment ? <a href={leadHubApi.quotationFileUrl(id, q.id)} download>{q.attachment.filename}</a> : (q.evidence_ref || "—")}</TableCell><TableCell>{q.decision}</TableCell></TableRow>)}
          {(lead.quotations ?? []).length === 0 && <TableRow><TableCell colSpan={6}>No quotation yet.</TableCell></TableRow>}
        </TableBody></Table>
      {lead.payment && <Alert severity="info" sx={{ mt: 1 }}>Payment: {lead.payment.status}{lead.payment.amount ? ` · ${inr(lead.payment.amount)}` : ""}{lead.payment.link_sent_at ? " · link shared" : ""}</Alert>}
      {ab.can_prepare_quotation && <ActionForm title="Prepare quotation" leadId={id} version={version} path="quotations" submitLabel="Save quotation" fields={[
        { name: "insurer", label: "Insurer", required: true }, { name: "insurance_type", label: "Insurance type" },
        { name: "premium", label: "Premium (₹)", kind: "number", required: true }, { name: "details", label: "Details", kind: "multiline" },
        { name: "file", label: "Quotation file", kind: "file", required: true }, { name: "revision_reason", label: "Revision reason (for a new version)" }]} />}
      {ab.can_decide_quotation && pending[0] && <ActionForm title="Record client decision" leadId={id} version={version} path="quotation-decision" extra={{ quotation: pending[0].id }} fields={[
        { name: "decision", label: "Decision", kind: "select", options: ["ACCEPTED", "REVISE", "DECLINED"], required: true }, { name: "note", label: "Note" }]} />}
      {ab.can_share_payment_link && <ActionForm title="Share payment link" leadId={id} version={version} path="payment-link" fields={[
        { name: "link_ref", label: "Link reference", required: true }, { name: "channel", label: "Channel", kind: "select", options: CH }]} />}
      {ab.can_confirm_payment && <ActionForm title="Confirm payment" leadId={id} version={version} path="payment" fields={[
        { name: "status", label: "Status", kind: "select", options: ["PAID", "FAILED", "EXPIRED"], required: true }, { name: "payment_ref", label: "Payment reference" },
        { name: "amount", label: "Amount (₹)", kind: "number" }, { name: "note", label: "Note" }]} />}
    </Paper>
  );
}

const SELECTABLE = ["SIP", "LUMPSUM", "LOAN", "INSURANCE"];

/** Purpose / Product stage: Goal Planning (stays on this stage) and the mandatory product choice. The server enforces both. */
function PurposeProductSection({ id, version, lead }: { id: number; version: number; lead: LeadBlock }) {
  const ab = lead.abilities;
  const pp = lead.purpose_product;
  if (!pp || !(ab.can_goal_plan || ab.can_select_product || pp.goal_planning || pp.selected_product)) return null;
  const loanOrIns = pp.selected_product === "LOAN" || pp.selected_product === "INSURANCE";
  return (
    <Stack spacing={1} sx={{ mt: 1 }} aria-label="Purpose / Product">
      <Typography variant="subtitle2">Purpose / Product</Typography>
      <Typography variant="body2">
        Goal Planning: {pp.goal_planning ? `saved${pp.goal_planning_note ? ` (${pp.goal_planning_note})` : ""}` : "not saved"} · Product: {pp.selected_product ?? "not selected"}
      </Typography>
      {ab.can_goal_plan && <ActionForm title="Goal Planning" leadId={id} version={version} path="rm/goal-planning" submitLabel="Save Goal Planning"
        fields={[{ name: "note", label: "Goal Planning note" }]} />}
      {ab.can_select_product && <ActionForm title="Select the product" leadId={id} version={version} path="rm/select-product" submitLabel="Save product"
        fields={[{ name: "product", label: "Product", kind: "select", options: SELECTABLE, required: true }]} />}
      {loanOrIns && <Alert severity="info">{pp.selected_product === "LOAN" ? "Loan" : "Insurance"} is selected. Raise it as its own lead from Create Lead; it follows its own workflow.</Alert>}
    </Stack>
  );
}

function RmFirstPanel({ id, version, lead }: { id: number; version: number; lead: LeadBlock }) {
  const ab = lead.abilities;
  const ppRaw = lead.purpose_product;
  const pp = ppRaw ? { goal_planning: ppRaw.goal_planning, selected: ppRaw.selected_product, blocked: ppRaw.goal_planning && !ppRaw.selected_product } : null;
  const open = (lead.proposals ?? []).filter((p) => p.response === "PENDING" || p.response === "CALLBACK");
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2">RM qualification (SIP / Lumpsum)</Typography>
      <Typography variant="caption">The RM contacts the client first. Operations receives a separate request only for each product the client is interested in.</Typography>
      <Table size="small" aria-label="Proposals"><TableHead><TableRow><TableCell>Product</TableCell><TableCell>Proposed by</TableCell><TableCell>Response</TableCell><TableCell>Operations request</TableCell></TableRow></TableHead>
        <TableBody>
          {(lead.proposals ?? []).map((p) => <TableRow key={p.id}><TableCell>{p.product}</TableCell><TableCell>{p.proposed_by}</TableCell><TableCell>{p.response}</TableCell><TableCell>{p.request ? p.request.lead_no : "—"}</TableCell></TableRow>)}
          {(lead.proposals ?? []).length === 0 && <TableRow><TableCell colSpan={4}>No product proposed yet.</TableCell></TableRow>}
        </TableBody></Table>
      <PurposeProductSection id={id} version={version} lead={lead} />
      {ab.can_propose && !pp?.blocked && <ActionForm title="Propose a product" leadId={id} version={version} path="proposals" fields={[
        { name: "product", label: "Product", kind: "select", options: pp?.goal_planning && pp.selected ? [pp.selected] : PRODUCTS, required: true }, { name: "notes", label: "Notes", kind: "multiline" }]} />}
      {ab.can_propose && pp?.blocked && <Alert severity="warning" role="alert" sx={{ mt: 1 }}>Next stage is blocked: select a product (SIP, Lumpsum, Loan or Insurance) above first.</Alert>}
      {/* One response form per proposal still awaiting an answer (PENDING or CALLBACK), each with its own anchor and API path. A proposal that has
          been answered (INTERESTED / NOT_INTERESTED) gets none. The journey button targets the form of the same product. */}
      {ab.can_respond && open.map((p) => <ActionForm key={p.id} title={`Record client response (${p.product})`} leadId={id} version={version} path={`proposals/${p.id}/response`} anchor={`action-rm-respond-${p.product}`} fields={[
        { name: "response", label: "Response", kind: "select", options: ["INTERESTED", "CALLBACK", "NOT_INTERESTED"], required: true }, { name: "interest_level", label: "Interest level" },
        { name: "objection", label: "Objection" }, { name: "next_followup_at", label: "Next follow-up", kind: "datetime" }, { name: "expected_amount", label: "Expected amount (₹)", kind: "number" }]} />)}
      {ab.can_reassign_rm && <><Divider sx={{ my: 1 }} /><ActionForm title="Reassign RM" leadId={id} version={version} path="reassign-rm" fields={[
        { name: "rm", label: "New RM (employee id)", kind: "number", required: true }, { name: "reason", label: "Reason", required: true }]} /></>}
    </Paper>
  );
}

function RmDocumentRequests({ id, requests }: { id: number; requests: NonNullable<LeadBlock["rm_document_requests"]> }) {
  if (requests.length === 0) return null;
  return (
    <Table size="small" aria-label="Document requests to the RM"><TableHead><TableRow><TableCell>Task</TableCell><TableCell>RM</TableCell><TableCell>Documents</TableCell><TableCell>Status</TableCell><TableCell>Submitted files</TableCell></TableRow></TableHead>
      <TableBody>
        {requests.map((r) => (
          <TableRow key={r.id}>
            <TableCell>{r.task_reference}</TableCell><TableCell>{r.rm.full_name}</TableCell><TableCell>{r.required_documents}</TableCell>
            <TableCell>{r.completed ? "Completed" : r.task_status === "CANCELLED" ? "Cancelled" : "Awaiting RM"}</TableCell>
            <TableCell>{r.files.length === 0 ? "None yet" : r.files.map((f) => <div key={f.id}><a href={leadHubApi.rmDocumentFileUrl(id, f.id)} download>{f.filename}</a></div>)}</TableCell>
          </TableRow>
        ))}
      </TableBody></Table>
  );
}

function OpsPanel({ id, version, lead }: { id: number; version: number; lead: LeadBlock }) {
  const ab = lead.abilities;
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2">Operations request</Typography>
      {lead.parent && <Typography variant="body2">Raised by the RM from {lead.parent.lead_no}. Credit for the RM, the source and Operations is recorded separately.</Typography>}
      <Typography variant="body2">KYC status: {lead.kyc_status ?? "not recorded"}{lead.kyc_status === "YES" ? " (document collection skipped)" : ""}</Typography>
      {ab.can_record_kyc && <ActionForm title="KYC status" leadId={id} version={version} path="ops/kyc" submitLabel="Save KYC status" fields={[
        { name: "status", label: "Is KYC already done?", kind: "select", options: ["YES", "NO"], required: true }, { name: "note", label: "Note" }]} />}
      {ab.can_collect_from_rm && <ActionForm title="Collect From RM" leadId={id} version={version} path="ops/collect-from-rm" submitLabel="Collect From RM" fields={[
        { name: "required_documents", label: "Documents the RM must collect", kind: "multiline", required: true }]} />}
      <RmDocumentRequests id={id} requests={lead.rm_document_requests ?? []} />
      {ab.can_complete_documents && <ActionForm title="Documents collected" leadId={id} version={version} path="ops/documents-done" fields={[{ name: "note", label: "Note" }]} />}
      {ab.can_onboard && <ActionForm title="Client onboarded" leadId={id} version={version} path="ops/onboard" fields={[{ name: "note", label: "Note" }]} />}
      {ab.can_share_purchase_link && <ActionForm title="Share purchase link" leadId={id} version={version} path="ops/purchase-link" fields={[
        { name: "link_ref", label: "Link reference", required: true }, { name: "channel", label: "Channel", kind: "select", options: CH }]} />}
      {ab.can_record_outcome && <ActionForm title="Record purchase outcome" leadId={id} version={version} path="ops/outcome" fields={[
        { name: "outcome", label: "Outcome", kind: "select", options: ["SUCCESS", "FAILED"], required: true }, { name: "reason", label: "Reason (if failed)" },
        { name: "reference", label: "Reference" }, { name: "event_date", label: "Date", kind: "date" }, { name: "amount", label: "Verified amount (₹)", kind: "number" },
        { name: "instalment_amount", label: "SIP instalment (₹)", kind: "number" }, { name: "proof_ref", label: "Proof reference" }]} />}
    </Paper>
  );
}
