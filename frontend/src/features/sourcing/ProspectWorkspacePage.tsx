/** Interactive prospect page: info, flow, calls, follow-ups, documents, assignment, RM selection,
 * completion evidence (auto-verified) and the full timeline. The source employee sees it read-only. */
import {
  Alert, Button, Chip, MenuItem, Paper, Stack, Step, StepLabel, Stepper, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { EvidencePanel } from "./EvidencePanel";
import { LinkTransactionDialog } from "./LinkTransactionDialog";
import { RmBoard } from "./RmBoard";
import { useMarkLeadRead } from "../leadInbox/leadInbox";
import { sourcingApi, type Workspace } from "./sourcingApi";
import { BackToList } from "../leadHub/BackToList";
import { useScrollToHash } from "../leadHub/useScrollToHash";
import { activeMilestone, milestonesOf } from "./milestones";
import { AssignmentSection, CallsSection, DocumentsSection, FollowUpsSection, TimelineSection } from "./WorkspaceParts";
import { ReasonDialog, STATUS_COLOR } from "./workspaceShared";

export function ProspectWorkspacePage() {
  const { id } = useParams();
  const pid = Number(id);
  const q = useQuery({ queryKey: ["sourcing", "workspace", pid], queryFn: () => sourcingApi.workspace(pid), enabled: Number.isFinite(pid) });
  useMarkLeadRead("business", pid, Boolean(q.data));
  useScrollToHash(!q.isPending);
  if (q.isPending) return <Typography>Loading…</Typography>;
  if (q.error || !q.data) return <><ApiErrorAlert error={q.error} /><BackToList label="Back" /></>;
  return <Workspace_ ws={q.data} />;
}

function Workspace_({ ws }: { ws: Workspace }) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["sourcing"] });
  const [stage, setStage] = useState("");
  const [dialog, setDialog] = useState<"not-interested" | "reopen" | "reverse" | null>(null);
  const [linking, setLinking] = useState(false);
  const a = ws.abilities;
  const i = ws.info;
  const closed = ["CANCELLED", "FAILED", "NOT_INTERESTED"].includes(i.status);
  const done = i.status === "COMPLETED";
  const milestones = milestonesOf(ws.flow, i.stage);
  const activeIndex = activeMilestone(milestones, ws.flow, i.stage);

  const move = useMutation({
    mutationFn: () => sourcingApi.stage(ws.id, ws.version, stage),
    onSuccess: () => { setStage(""); refresh(); },
  });
  const act = useMutation({
    mutationFn: async ({ kind, reason }: { kind: "not-interested" | "reopen" | "reverse"; reason: string }): Promise<unknown> =>
      kind === "not-interested" ? sourcingApi.notInterested(ws.id, ws.version, reason)
        : kind === "reopen" ? sourcingApi.reopen(ws.id, ws.version, reason) : sourcingApi.reverse(ws.id, reason),
    onSuccess: () => { setDialog(null); refresh(); },
  });
  const needsRm = i.product === "SIP" || i.product === "LUMPSUM";

  return (
    <Stack spacing={2}>
      <BackToList />
      <Paper sx={{ p: 2 }} aria-labelledby="prospect-title">
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <Typography id="prospect-title" variant="h2" component="h1">{i.name}</Typography>
          <Chip label={i.product_label} />
          <Chip color={STATUS_COLOR[i.status] ?? "default"} label={i.status_label} />
          {a.read_only && <Chip variant="outlined" label="Read-only (you are the source)" />}
        </Stack>
        <Stack direction={{ xs: "column", md: "row" }} spacing={3} sx={{ mt: 1.5, flexWrap: "wrap" }}>
          <Info label="Mobile" value={i.mobile} />
          <Info label="Source employee (KPI credit)" value={i.source_employee?.full_name ?? "None: created by an Admin (no sourcing credit)"} />
          <Info label="Processing department" value={i.processing_department.name} />
          <Info label="Processing employee" value={i.processing_employee?.full_name ?? "Not assigned"} />
          <Info label="Client owner" value={i.client_owner?.full_name ?? (needsRm ? "RM not selected" : "—")} />
          <Info label="Expected value" value={i.expected_value ? `₹${i.expected_value}` : "—"} />
          <Info label="Submitted" value={<DateTimeText value={i.created_at} />} />
        </Stack>
        {i.details && <Typography variant="body2" sx={{ mt: 1 }}>{i.details}</Typography>}
        {i.close_reason && <Alert severity="info" sx={{ mt: 1 }}>Reason: {i.close_reason}</Alert>}
        {done && ws.client && (
          <Alert severity="success" role="status" sx={{ mt: 1 }}>
            Verified and completed automatically. Client: {ws.client.code} — {ws.client.name}
            {ws.credit ? ` · Source credit ₹${ws.credit.amount} (${ws.credit.state.toLowerCase()})` : ""}
            {" "}
            {ws.client.type === "loan" && <Button size="small" component={RouterLink} to={`/loan-clients/${ws.client.id}`}>Open Loan client</Button>}
          </Alert>
        )}
      </Paper>

      <Paper id="stage-form" tabIndex={-1} sx={{ p: 2 }} aria-labelledby="flow-title">
        <Typography id="flow-title" variant="h3" component="h2">Stage</Typography>
        <Stepper activeStep={activeIndex} alternativeLabel sx={{ my: 2 }}>
          {milestones.map((m, n) => (
            <Step key={m.key} completed={done || n < activeIndex}>
              <StepLabel optional={n === activeIndex && m.sub ? <Typography variant="caption">{m.sub}</Typography> : undefined}>{m.label}</StepLabel>
            </Step>
          ))}
        </Stepper>
        {i.stage === "FOLLOW_UP" && <Chip size="small" variant="outlined" label="Earlier record: Follow-up scheduled. Move it on from the stage list." sx={{ mb: 1 }} />}
        <Typography variant="body2" sx={{ mb: 1 }}>Current stage: <strong>{i.stage_label}</strong>. Verified and Completed are set by the system only after valid evidence is submitted.</Typography>
        {a.can_work && !closed && !done && (
          <Stack direction={{ xs: "column", md: "row" }} spacing={1}>
            {/* Insurance V2, RM-first and Operations leads move only through their own business actions; the server sends no options for them. */}
            {ws.stage_options.length > 0 && (
              <>
                <TextField select size="small" label="Move to stage" value={stage} sx={{ minWidth: 260 }} onChange={(e) => setStage(e.target.value)}>
                  {ws.stage_options.map((o) => <MenuItem key={o.code} value={o.code}>{o.label}</MenuItem>)}
                </TextField>
                <Button variant="contained" disabled={!stage || move.isPending} onClick={() => move.mutate()}>Update stage</Button>
              </>
            )}
            {i.product !== "INSURANCE" && <Button variant="outlined" onClick={() => setLinking(true)}>Link transaction</Button>}
            <Button color="warning" onClick={() => setDialog("not-interested")}>Not interested</Button>
          </Stack>
        )}
        {linking && <LinkTransactionDialog p={{ id: ws.id, version: ws.version, name: i.name, product: i.product, source_employee: i.source_employee, transaction: null }} onClose={() => setLinking(false)} />}
        <ApiErrorAlert error={move.error} />
        {a.can_reopen && <Button sx={{ mt: 1 }} onClick={() => setDialog("reopen")}>Reopen</Button>}
        {a.can_reverse && <Button sx={{ mt: 1 }} color="error" onClick={() => setDialog("reverse")}>Reverse completion (Admin)</Button>}
      </Paper>

      <AssignmentSection ws={ws} />
      {needsRm && !done && (a.can_select_rm || i.client_owner) && <RmBoard ws={ws} />}
      {a.can_work && a.can_submit_evidence && !closed && !done && <EvidencePanel ws={ws} />}
      <CallsSection ws={ws} />
      <FollowUpsSection ws={ws} />
      <DocumentsSection ws={ws} />
      <TimelineSection id={ws.id} version={ws.version} status={i.status} />

      {dialog && (
        <ReasonDialog
          title={dialog === "not-interested" ? "Mark as not interested" : dialog === "reopen" ? "Reopen prospect" : "Reverse completion"}
          label="Reason (recorded with your name and time)"
          confirm={dialog === "not-interested" ? "Close prospect" : dialog === "reopen" ? "Reopen" : "Reverse"}
          color={dialog === "reverse" ? "error" : "primary"} pending={act.isPending} error={act.error}
          onClose={() => setDialog(null)} onConfirm={(reason) => act.mutate({ kind: dialog, reason })}
        />
      )}
    </Stack>
  );
}

function Info({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div>
      <Typography variant="caption" color="text.secondary">{label}</Typography>
      <Typography variant="body2" component="div">{value ?? "—"}</Typography>
    </div>
  );
}
