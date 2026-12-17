/** Package 8: one portfolio update (obligation): its items, the safe event history, and the two
 * actions only the responsible RM has - Unable to Assess (reason + follow-up date) and Resume. The
 * server validates the follow-up window (30 days, working days) and says which action is allowed. */
import { Alert, Button, Chip, Link as MuiLink, Paper, Stack, Typography } from "@mui/material";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { StatusChip } from "../../components/StatusChip";
import { ActionDialog } from "./Dialogs";
import { inr, PRODUCT_LABEL } from "./labels";
import { day } from "./parts";
import type { PortfolioUpdateEvent, PortfolioUpdateItem } from "./portfolioApi";
import { useMarkUnable, usePortfolioUpdate, useResume } from "./portfolioQueries";
import { KIND_LABEL, OBLIGATION_STATUS_LABEL, reminderText } from "./PortfolioUpdatesPage";

const EVENT_LABEL: Record<string, string> = {
  "pu.opened": "Portfolio update opened", "pu.item_added": "Redemption added", "pu.correction_added": "Correction opened",
  "pu.item_declared": "Declared in a review", "pu.declaration_withdrawn": "Declaration withdrawn",
  "pu.item_covered": "Covered by an accepted review", "pu.item_not_covered": "Not covered", "pu.item_voided": "Redemption voided",
  "pu.unable": "Marked unable to assess", "pu.resumed": "Assessment resumed", "pu.resolved": "Resolved", "pu.cancelled": "Cancelled",
  "pu.responsibility_transferred": "Responsibility moved", "pu.followup_due_sent": "Follow-up reminder sent",
  "pu.reminder_sent": "Reminder sent", "pu.escalation_sent": "Escalation sent", "pu.no_recipient": "No one could be notified",
  "pu.stage_skipped": "Earlier reminder skipped",
};
const ITEM_TONE = { PENDING: "warning", COVERED: "success", VOIDED: "neutral" } as const;
const ITEM_LABEL = { PENDING: "Pending", COVERED: "Covered", VOIDED: "Voided" } as const;

function outcomeText(event: PortfolioUpdateEvent): string {
  const o = event.outcome;
  if (!o) return "";
  if (event.action === "pu.responsibility_transferred") return `${o.from_rm_name || "—"} → ${o.to_rm_name || "—"}`;
  if (event.action === "pu.unable") return o.next_followup_on ? `follow-up ${day(String(o.next_followup_on))}${o.moved_to_working_day ? " (moved to a working day)" : ""}` : "";
  if (o.amount !== undefined) return `${inr(o.amount as string)} · ${o.reference ?? ""}`;
  return o.stage ? `${String(o.stage)} ${o.number ?? ""}`.trim() : "";
}

export function PortfolioUpdateDetailPage() {
  const id = Number(useParams().id);
  const detail = usePortfolioUpdate(id);
  const unable = useMarkUnable(id);
  const resume = useResume(id);
  const [asking, setAsking] = useState(false);
  if (detail.isPending) return <Typography>Loading…</Typography>;
  if (detail.isError) return (
    <Stack spacing={1}><ApiErrorAlert error={detail.error} /><div><MuiLink component={Link} to="/portfolio-updates">Back to portfolio updates</MuiLink></div></Stack>
  );
  const u = detail.data;
  const close = () => { setAsking(false); unable.reset(); };
  const columns: Column<PortfolioUpdateItem>[] = [
    { key: "amount", header: "Amount", render: (i) => inr(i.amount) },
    { key: "product", header: "Product", render: (i) => PRODUCT_LABEL[i.product_category] ?? i.product_category },
    { key: "date", header: "Execution date", render: (i) => day(i.execution_date) },
    { key: "ref", header: "Reference", render: (i) => i.reference },
    { key: "rm", header: "RM at the redemption", render: (i) => i.frozen_rm_name },
    { key: "status", header: "Status", render: (i) => <StatusChip label={ITEM_LABEL[i.status]} tone={ITEM_TONE[i.status]} /> },
    { key: "note", header: "", render: (i) => (i.status === "VOIDED" ? i.void_reason : i.covered_at ? <DateTimeText value={i.covered_at} /> : "") },
  ];
  return (
    <Stack spacing={2}>
      <MuiLink component={Link} to="/portfolio-updates">Back to portfolio updates</MuiLink>
      <PageHeader eyebrow={KIND_LABEL[u.kind]} title={`${u.client.code} · ${u.client.name}`}
        subtitle={<Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <StatusChip label={OBLIGATION_STATUS_LABEL[u.status] ?? u.status} tone={u.status === "OPEN" ? "warning" : u.status === "UNABLE" ? "info" : "neutral"} />
          {u.overdue && <Chip size="small" color="error" label="Overdue" />}
          {u.no_recipient && <Chip size="small" color="warning" label="No recipient for the last reminder" />}
        </Stack>}
        actions={<>
          {u.can_mark_unable && <Button variant="outlined" onClick={() => setAsking(true)}>Unable to assess</Button>}
          {u.can_resume && <Button variant="contained" disabled={resume.isPending} onClick={() => resume.mutate(u.version)}>Resume assessment</Button>}
        </>} />
      <ApiErrorAlert error={resume.error} />
      {u.status === "UNABLE" && (
        <Alert severity="info">Unable to assess: {u.unable_reason || "no reason recorded"}. Next follow-up {day(u.next_followup_on)}. The update stays open until a portfolio review that declares it is accepted.</Alert>
      )}
      {u.status === "OPEN" && <Alert severity="warning">Refresh the client's portfolio in a portfolio review and declare these redemptions in it. An Admin must accept the review.</Alert>}
      <Paper component="section" aria-label="Summary" sx={{ p: 2 }}>
        <Typography>Responsible RM: <strong>{u.responsible_rm.name}</strong> · {u.pending_items} pending · {u.covered_items} covered · outstanding {inr(u.outstanding_amount)}</Typography>
        <Typography color="text.secondary">Opened <DateTimeText value={u.opened_at} /> · next follow-up {day(u.next_followup_on)} · reminders: {reminderText(u)}</Typography>
        <MuiLink component={Link} to={`/clients/${u.client.id}`}>Open the client</MuiLink>
      </Paper>
      <Typography variant="h3" component="h2">Redemptions</Typography>
      <DataTable caption="Redemption items" columns={columns} rows={u.items} getRowId={(i) => i.id} total={u.items.length} page={0} onPageChange={() => undefined} emptyMessage="No items." />
      <Paper component="section" aria-label="History" sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>History</Typography>
        <Stack component="ol" spacing={1} sx={{ listStyle: "none", p: 0, m: 0 }}>
          {u.events.map((e) => (
            <li key={e.id}>
              <Typography><strong>{EVENT_LABEL[e.action] ?? e.action}</strong> · {e.actor_name} · <DateTimeText value={e.created_at} /></Typography>
              {outcomeText(e) && <Typography color="text.secondary">{outcomeText(e)}</Typography>}
              {e.reason && <Typography color="text.secondary">Reason: {e.reason}</Typography>}
              {e.reference && <Typography color="text.secondary">Reference: {e.reference}</Typography>}
            </li>
          ))}
        </Stack>
      </Paper>
      {asking && (
        <ActionDialog open title="Unable to assess" submitLabel="Save" pending={unable.isPending} error={unable.error} onClose={close}
          intro="Say why the portfolio cannot be assessed now and when you will look again. The update stays open and reminders continue."
          fields={[{ name: "reason", label: "Reason", required: true, multiline: true }, { name: "next_followup_on", label: "Next follow-up date", required: true, type: "date", helper: "Within 30 days; a weekend or holiday moves to the next working day." }]}
          onSubmit={(v) => unable.mutateAsync({ reason: v.reason, next_followup_on: v.next_followup_on, version: u.version }).then(close, () => undefined)}
          onReload={() => { void detail.refetch(); unable.reset(); }} />
      )}
    </Stack>
  );
}
