import { Alert, Button, Link as MuiLink, Stack, Typography } from "@mui/material";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import type { ReasonInput, VerifyInput } from "./api";
import { ActionDialog, type Field } from "./Dialogs";
import { inr, PRODUCT_LABEL } from "./labels";
import { day, ExecutionStatusChip, Facts, HistoryPanel } from "./parts";
import { useExecution, useExecutionAction, type ExecutionAction } from "./queries";

const SPECS: Record<ExecutionAction, { title: string; intro: string; submit: string; tone?: "error"; fields: Field[] }> = {
  verify: { title: "Verify execution", submit: "Verify", intro: "Verifying makes this amount actual outflow and asks the relationship manager to refresh the client's portfolio.",
    fields: [{ name: "note", label: "Note" }, { name: "decision_ref", label: "Decision reference" }] },
  reject: { title: "Reject execution", submit: "Reject", tone: "error", intro: "A rejected execution never counts as outflow; its amount and reference are released.",
    fields: [{ name: "reason", label: "Reason", required: true, multiline: true, minLength: 5 }] },
  void: { title: "Void verified execution", submit: "Void execution", tone: "error", intro: "Voiding corrects a verified execution: it stops counting as outflow from now on. If the portfolio update it created is already covered, a correction update is opened.",
    fields: [{ name: "reason", label: "Reason", helper: "At least 10 characters.", required: true, multiline: true, minLength: 10 }] },
};

export function RedemptionExecutionDetailPage() {
  const id = Number(useParams().id);
  const execution = useExecution(id);
  const action = useExecutionAction(id);
  const [open, setOpen] = useState<ExecutionAction | null>(null);
  if (execution.isPending) return <Typography>Loading…</Typography>;
  if (execution.isError) return (
    <Stack spacing={1}><ApiErrorAlert error={execution.error} /><div><MuiLink component={Link} to="/redemptions">Back to redemptions</MuiLink></div></Stack>
  );
  const x = execution.data;
  const close = () => { setOpen(null); action.reset(); };
  const send = (kind: ExecutionAction, values: Record<string, string>) =>
    action.mutateAsync({ action: kind, input: { version: x.version, ...values } as VerifyInput | ReasonInput }).then(close, () => undefined);
  return (
    <Stack spacing={2}>
      <MuiLink component={Link} to={`/redemptions/requests/${x.request}`}>Back to request #{x.request}</MuiLink>
      <PageHeader eyebrow="Redemption execution" title={`Execution #${x.id} · ${x.client.code} · ${x.client.name}`} subtitle={<ExecutionStatusChip status={x.status} />}
        actions={<>
          {x.can_verify && <Button variant="contained" onClick={() => setOpen("verify")}>Verify</Button>}
          {x.can_reject && <Button variant="outlined" onClick={() => setOpen("reject")}>Reject</Button>}
          {x.can_void && <Button variant="outlined" onClick={() => setOpen("void")}>Void</Button>}
        </>} />
      {x.status === "RECORDED" && <Alert severity="warning">This execution is waiting for verification. It is not outflow until it is verified.</Alert>}
      <Facts label="Execution" rows={[
        ["Request", <MuiLink key="r" component={Link} to={`/redemptions/requests/${x.request}`}>#{x.request}</MuiLink>],
        ["Product", PRODUCT_LABEL[x.product_category] ?? x.product_category], ["Amount", inr(x.amount)], ["Execution date", day(x.execution_date)],
        ["Reference", x.reference], ["Evidence note", x.evidence_note || "—"], ["Recorded", <DateTimeText key="s" value={x.submitted_at} />],
        ...(x.verified_at ? [[x.status === "REJECTED" ? "Rejected" : "Verified", <span key="v"><DateTimeText value={x.verified_at} />{x.decision_note ? ` · ${x.decision_note}` : ""}</span>] as [string, React.ReactNode]] : []),
        ...(x.voided_at ? [["Voided", <span key="vo"><DateTimeText value={x.voided_at} /> · {x.void_reason}</span>] as [string, React.ReactNode]] : []),
      ]} />
      <HistoryPanel events={x.events} />
      {open && (
        <ActionDialog key={open} open title={SPECS[open].title} intro={SPECS[open].intro} fields={SPECS[open].fields} submitLabel={SPECS[open].submit}
          tone={SPECS[open].tone} pending={action.isPending} error={action.error} onClose={close} onSubmit={(v) => void send(open, v)}
          onReload={() => { void execution.refetch(); action.reset(); }} />
      )}
    </Stack>
  );
}
