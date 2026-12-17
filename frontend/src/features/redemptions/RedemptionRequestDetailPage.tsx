import { Alert, Button, Link as MuiLink, Stack, Typography } from "@mui/material";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import type { ApproveInput, ReasonInput, RedemptionExecution, RedemptionRequestDetail, ResubmitInput } from "./api";
import { ActionDialog, type Field } from "./Dialogs";
import { RecordExecutionDialog } from "./Dialogs";
import { inr, PRODUCT_LABEL, SOURCE_LABEL } from "./labels";
import { AmountsPanel, day, ExecutionStatusChip, Facts, HistoryPanel, RequestStatusChip } from "./parts";
import { useRequest, useRequestAction, type RequestAction } from "./queries";

const REASON: Field[] = [{ name: "reason", label: "Reason", required: true, multiline: true, minLength: 5 }];

interface Spec { title: string; intro?: string; fields: (r: RedemptionRequestDetail) => Field[]; submit: string; tone?: "error"; }
const SPECS: Record<RequestAction, Spec> = {
  approve: { title: "Approve request", submit: "Approve", intro: "You may approve up to the requested amount. Approval does not execute anything.",
    fields: (r) => [{ name: "approved_amount", label: "Approved amount (₹)", required: true, initial: String(r.amounts.requested) },
      { name: "note", label: "Note" }, { name: "decision_ref", label: "Decision reference" }] },
  return: { title: "Return for correction", submit: "Return", fields: () => REASON },
  reject: { title: "Reject request", submit: "Reject", tone: "error", intro: "A rejected request is final and can never be reopened.", fields: () => REASON },
  resubmit: { title: "Correct and resubmit", submit: "Resubmit",
    fields: (r) => [{ name: "requested_amount", label: "Requested amount (₹)", required: true, initial: String(r.amounts.requested) },
      { name: "note", label: "Note", initial: r.note }] },
  cancel: { title: "Cancel request", submit: "Cancel request", tone: "error", fields: () => REASON },
  close: { title: "Close request", submit: "Close request", intro: "The part of the approved amount that was not executed is abandoned.", fields: () => REASON },
};

function waitingNotice(r: RedemptionRequestDetail): string | null {
  if (r.status === "SUBMITTED") return "This request is waiting for Operations approval.";
  if (r.status === "RETURNED") return "This request was returned for correction. The person who raised it can correct and resubmit it.";
  const recorded = r.executions.filter((x) => x.status === "RECORDED").length;
  if (recorded) return `${recorded} execution${recorded === 1 ? " is" : "s are"} waiting for verification.`;
  return null;
}

export function RedemptionRequestDetailPage() {
  const id = Number(useParams().id);
  const request = useRequest(id);
  const action = useRequestAction(id);
  const [open, setOpen] = useState<RequestAction | null>(null);
  const [recording, setRecording] = useState(false);
  if (request.isPending) return <Typography>Loading…</Typography>;
  if (request.isError) return (
    <Stack spacing={1}><ApiErrorAlert error={request.error} /><div><MuiLink component={Link} to="/redemptions">Back to redemptions</MuiLink></div></Stack>
  );
  const r = request.data;
  const close = () => { setOpen(null); action.reset(); };
  const send = (kind: RequestAction, values: Record<string, string>) => {
    const input = { version: r.version, ...values } as ApproveInput | ReasonInput | ResubmitInput;
    action.mutateAsync({ action: kind, input }).then(close, () => undefined);
  };
  const buttons: [boolean, RequestAction, string, "contained" | "outlined"][] = [
    [r.can_approve, "approve", "Approve", "contained"], [r.can_return, "return", "Return", "outlined"],
    [r.can_reject, "reject", "Reject", "outlined"], [r.can_resubmit, "resubmit", "Correct and resubmit", "contained"],
    [r.can_close, "close", "Close", "outlined"], [r.can_cancel, "cancel", "Cancel request", "outlined"],
  ];
  const columns: Column<RedemptionExecution>[] = [
    { key: "id", header: "Execution", render: (x) => <strong>#{x.id}</strong> },
    { key: "amount", header: "Amount", render: (x) => inr(x.amount) },
    { key: "date", header: "Date", render: (x) => day(x.execution_date) },
    { key: "reference", header: "Reference", render: (x) => x.reference },
    { key: "status", header: "Status", render: (x) => <ExecutionStatusChip status={x.status} /> },
    { key: "open", header: "", render: (x) => <MuiLink component={Link} to={`/redemptions/executions/${x.id}`}>Open</MuiLink> },
  ];
  const notice = waitingNotice(r);
  const spec = open ? SPECS[open] : null;
  return (
    <Stack spacing={2}>
      <MuiLink component={Link} to="/redemptions">Back to redemptions</MuiLink>
      <PageHeader eyebrow="Redemption request" title={`Request #${r.id} · ${r.client.code} · ${r.client.name}`}
        subtitle={<RequestStatusChip status={r.status} />}
        actions={<>
          {buttons.filter(([can]) => can).map(([, kind, label, variant]) => <Button key={kind} variant={variant} onClick={() => setOpen(kind)}>{label}</Button>)}
          {r.can_record_execution && <Button variant="contained" onClick={() => setRecording(true)}>Record execution</Button>}
        </>} />
      {notice && <Alert severity={r.status === "APPROVED" ? "warning" : "info"}>{notice}</Alert>}
      <Facts label="Request" rows={[
        ["Client", `${r.client.code} · ${r.client.name}`], ["Product", PRODUCT_LABEL[r.product_category] ?? r.product_category],
        ["Relationship manager (at request)", r.rm.name], ["Source", SOURCE_LABEL[r.source]], ["Request date", day(r.request_date)],
        ["Note", r.note || "—"], ...(r.prior_auth_ref ? [["Prior authorization", `${r.prior_auth_ref} (${day(r.prior_auth_date)})`] as [string, string]] : []),
        ["Raised", <DateTimeText key="i" value={r.initiated_at} />],
        ...(r.decided_at ? [["Decision", <span key="d"><DateTimeText value={r.decided_at} />{r.decision_note ? ` · ${r.decision_note}` : ""}{r.decision_ref ? ` · Ref ${r.decision_ref}` : ""}</span>] as [string, React.ReactNode]] : []),
        ...(r.closed_at ? [["Closed", <span key="c"><DateTimeText value={r.closed_at} /> · {r.close_reason}</span>] as [string, React.ReactNode]] : []),
      ]} />
      <AmountsPanel amounts={r.amounts} />
      <Typography variant="h3" component="h2">Executions</Typography>
      <DataTable caption="Executions of this request" columns={columns} rows={r.executions} getRowId={(x) => x.id} total={r.executions.length}
        page={0} onPageChange={() => undefined} emptyMessage="No execution has been recorded yet." />
      <HistoryPanel events={r.events} />
      {spec && open && (
        <ActionDialog key={open} open title={spec.title} intro={spec.intro} fields={spec.fields(r)} submitLabel={spec.submit} tone={spec.tone}
          pending={action.isPending} error={action.error} onClose={close} onSubmit={(v) => send(open, v)}
          onReload={() => { void request.refetch(); action.reset(); }} />
      )}
      {recording && <RecordExecutionDialog requestId={r.id} remaining={r.amounts.remaining} open onClose={() => setRecording(false)} />}
    </Stack>
  );
}
