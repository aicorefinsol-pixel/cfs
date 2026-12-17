import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { leadsApi } from "../../api/endpoints";
import { PERM, type LeadDetail } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { CallHistory } from "./CallHistory";
import { ClosureSection } from "./ClosureMarketing";
import { LeadFormDialog } from "./LeadFormDialog";
import { LEAD_EVENT_LABEL, LEAD_SOURCE_LABEL, LEAD_STAGE_LABEL, RM_INACTIVE_LABEL } from "./labels";
import { useAssignableRms, useAssignLead, useLead } from "./queries";

function AssignDialog({ lead, onClose }: { lead: LeadDetail; onClose: () => void }) {
  const rms = useAssignableRms(true);
  const assign = useAssignLead(lead.id);
  const [rm, setRm] = useState<number | "">("");
  const [reason, setReason] = useState("");
  const reassign = lead.assigned_rm !== null;
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>{reassign ? "Reassign lead" : "Assign lead"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField select size="small" label="Relationship Manager" value={rm} onChange={(e) => setRm(Number(e.target.value))}>
            {(rms.data ?? []).filter((r) => r.id !== lead.assigned_rm).map((r) => <MenuItem key={r.id} value={r.id}>{r.full_name}</MenuItem>)}
          </TextField>
          {reassign && <TextField size="small" label="Reason for reassigning" required value={reason} onChange={(e) => setReason(e.target.value)} />}
          <ApiErrorAlert error={assign.error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={rm === "" || assign.isPending}
          onClick={() => assign.mutate({ rm: rm as number, version: lead.version, reason }, { onSuccess: onClose })}>
          {reassign ? "Reassign" : "Assign"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** D-18 (approved 18 Oct): Admin gives a single-use approval for THIS lead and THIS exact mobile
 * number when it already belongs to a client; the RM then resubmits the conversion. Never for
 * PAN. The server checks the permission, the reason, the lead stage and the number (N1). */
function MobileOverrideDialog({ lead, onClose }: { lead: LeadDetail; onClose: () => void }) {
  const [mobile, setMobile] = useState("");
  const [reason, setReason] = useState("");
  const approve = useMutation({ mutationFn: () => leadsApi.approveMobileOverride(lead.id, mobile.trim(), reason.trim()) });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>Approve duplicate mobile</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            One-time approval for converting {lead.ref} with a mobile number that already belongs to a client. It is used once, cannot be changed, and is recorded with your reason. PAN can never be overridden.
          </Typography>
          {approve.isSuccess ? (
            <Alert severity="success" role="status">Approved. The Relationship Manager can now convert this lead with that number.</Alert>
          ) : (
            <>
              <TextField size="small" label="Mobile number to approve" required value={mobile} onChange={(e) => setMobile(e.target.value)} />
              <TextField size="small" label="Reason" required multiline minRows={2} value={reason} onChange={(e) => setReason(e.target.value)}
                helperText="At least 5 characters." />
              <ApiErrorAlert error={approve.error} />
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{approve.isSuccess ? "Close" : "Cancel"}</Button>
        {!approve.isSuccess && (
          <Button variant="contained" disabled={!mobile.trim() || reason.trim().length < 5 || approve.isPending} onClick={() => approve.mutate()}>
            Approve
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}

export function LeadDetailPage() {
  const id = Number(useParams().id);
  const { hasPerm } = useAuth();
  const lead = useLead(id);
  const [editing, setEditing] = useState(false);
  const [assigning, setAssigning] = useState(false);
  const [overriding, setOverriding] = useState(false);
  if (lead.isError) return <ApiErrorAlert error={lead.error} />;
  const l = lead.data;
  if (!l) return <Typography>Loading…</Typography>;
  const terminal = l.stage === "CONVERTED" || l.stage === "CLOSED";
  return (
    <Stack spacing={2}>
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
        <Box>
          <Typography variant="h2" component="h1">{l.ref} · {l.name}</Typography>
          <Typography color="text.secondary">Stage: {LEAD_STAGE_LABEL[l.stage]}</Typography>
        </Box>
        <Stack direction="row" spacing={1}>
          {hasPerm(PERM.viewLeadSource) && <Button component={RouterLink} to={`/leads/${l.id}/source-journey`}>Source journey</Button>}
        {!terminal && (
          <Stack direction="row" spacing={1}>
            {hasPerm(PERM.editLeadDetails) && <Button onClick={() => setEditing(true)}>Edit details</Button>}
            {hasPerm(PERM.assignLead) && <Button variant="contained" onClick={() => setAssigning(true)}>{l.assigned_rm ? "Reassign" : "Assign"}</Button>}
            {hasPerm(PERM.overrideDuplicateMobile) && l.stage === "ASSIGNED" && (
              <Button onClick={() => setOverriding(true)}>Approve duplicate mobile</Button>
            )}
          </Stack>
        )}
        </Stack>
      </Stack>
      {terminal && <Alert severity="info">This lead is {LEAD_STAGE_LABEL[l.stage].toLowerCase()} and can no longer be changed.</Alert>}
      {l.rm_inactive_reason && <Alert severity="warning">{RM_INACTIVE_LABEL[l.rm_inactive_reason]}. Reassign this lead.</Alert>}
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">Details</Typography>
        <Box component="dl" sx={{ display: "grid", gridTemplateColumns: "180px 1fr", rowGap: 0.5, m: 0 }}>
          {([["Phone", l.phone], ["Email", l.email || "—"], ["City", l.city || "—"], ["Product interest", l.product_interest || "—"],
            ["Marketing remarks", l.marketing_remarks || "—"], ["Relationship Manager", l.assigned_rm_name ?? "Unassigned"]] as const).map(([k, v]) => (
            <Box key={k} sx={{ display: "contents" }}><dt>{k}</dt><dd style={{ margin: 0 }}>{v}</dd></Box>
          ))}
          {l.source && <Box sx={{ display: "contents" }}><dt>Original source</dt><dd style={{ margin: 0 }}>{LEAD_SOURCE_LABEL[l.source.code]}{l.source.detail ? ` (${l.source.detail})` : ""}</dd></Box>}
        </Box>
      </Paper>
      <ClosureSection lead={l} terminal={terminal} />
      <CallHistory calls={l.call_history} nextFollowupAt={l.next_followup_at} />
      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">History</Typography>
        <Stack component="ol" spacing={1} sx={{ m: 0, pl: 3 }}>
          {l.events.map((e) => (
            <li key={e.id}>
              <strong>{LEAD_EVENT_LABEL[e.action] ?? e.action}</strong> by {e.actor} · <DateTimeText value={e.created_at} />
              {e.reason && <Typography variant="body2" color="text.secondary">Reason: {e.reason}</Typography>}
            </li>
          ))}
        </Stack>
      </Paper>
      {editing && <LeadFormDialog lead={l} onClose={() => setEditing(false)} onSaved={() => setEditing(false)} />}
      {assigning && <AssignDialog lead={l} onClose={() => setAssigning(false)} />}
      {overriding && <MobileOverrideDialog lead={l} onClose={() => setOverriding(false)} />}
    </Stack>
  );
}
