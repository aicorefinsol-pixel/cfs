/** CRM identity links: the history of one relationship and its correction. A revoked link stays
 * visible here as history; it is not valid anywhere else. Shown only to eligible Insurance
 * verifiers (the server refuses everyone else). */
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import type { InsuranceClient } from "./clientPolicyApi";
import { insuranceWorkApi, type CrmLink } from "./workApi";

export function CrmLinkList({ links, onRevoked }: { links: CrmLink[]; onRevoked: () => void }) {
  const [revoking, setRevoking] = useState<CrmLink | null>(null);
  if (links.length === 0) return <Typography variant="body2" color="text.secondary">No CRM links.</Typography>;
  return (
    <Stack spacing={1}>
      {links.map((link) => (
        <Alert key={link.id} severity={link.status === "ACTIVE" ? "success" : "warning"}
          action={link.can_revoke ? <Button color="inherit" size="small" onClick={() => setRevoking(link)}>Revoke</Button> : undefined}>
          <Typography variant="body2">{link.client_code} ↔ {link.insurance_client_name ?? "a record outside your access"} · CRM record #{link.crm_transaction} · {link.method_label} · {link.status === "ACTIVE" ? "Verified" : "Revoked"}</Typography>
          {link.verified_at && <Typography variant="caption" display="block">Verified by {link.verified_by_name ?? "—"}, <DateTimeText value={link.verified_at} />{link.evidence_ref && ` · evidence ${link.evidence_ref}`}{link.note && ` · ${link.note}`}</Typography>}
          {link.revoked_at && <Typography variant="caption" display="block">Revoked by {link.revoked_by_name ?? "—"}, <DateTimeText value={link.revoked_at} /> · {link.revoke_reason}</Typography>}
        </Alert>
      ))}
      {revoking && <RevokeDialog link={revoking} onClose={() => setRevoking(null)} onDone={() => { setRevoking(null); onRevoked(); }} />}
    </Stack>
  );
}

function RevokeDialog({ link, onClose, onDone }: { link: CrmLink; onClose: () => void; onDone: () => void }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const revoke = useMutation({
    mutationFn: () => insuranceWorkApi.revoke(link.id, reason.trim()),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["insurance"] });
      onDone();
    },
  });
  return (
    <Dialog open onClose={revoke.isPending ? undefined : onClose} fullWidth maxWidth="xs">
      <DialogTitle>Revoke this CRM link</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2">This identity link stops being valid, including any other business that relies on it. A replacement needs a new verification. Nothing is deleted.</Typography>
          <TextField required multiline minRows={2} label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
          <ApiErrorAlert error={revoke.error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={revoke.isPending}>Cancel</Button>
        <Button color="warning" variant="contained" disabled={!reason.trim() || revoke.isPending} onClick={() => revoke.mutate()}>Revoke link</Button>
      </DialogActions>
    </Dialog>
  );
}

/** The responsible employee of a record the CRM workflow created may pass it on. Nothing is
 * fetched until asked for; the server refuses anyone else. */
function HandOver({ client }: { client: InsuranceClient }) {
  const qc = useQueryClient();
  const [shown, setShown] = useState(false);
  const [employee, setEmployee] = useState("");
  const [reason, setReason] = useState("");
  const choices = useQuery({ queryKey: ["insurance", "handover", client.id], queryFn: () => insuranceWorkApi.handoverChoices(client.id), enabled: shown, retry: false });
  const save = useMutation({
    mutationFn: () => insuranceWorkApi.handOver(client.id, client.version, Number(employee), reason.trim()),
    onSuccess: async () => { setShown(false); await qc.invalidateQueries({ queryKey: ["insurance"] }); },
  });
  if (!shown) return <Box sx={{ mt: 1 }}><Button size="small" onClick={() => setShown(true)}>Hand over responsibility (CRM-created record)</Button></Box>;
  return (
    <Stack spacing={1} sx={{ mt: 1, maxWidth: 420 }}>
      {choices.isError && <ApiErrorAlert error={choices.error} />}
      <TextField select size="small" label="New responsible employee" value={employee} onChange={(e) => setEmployee(e.target.value)}>
        {(choices.data ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.full_name}</MenuItem>)}
      </TextField>
      <TextField size="small" label="Reason for the hand-over" value={reason} onChange={(e) => setReason(e.target.value)} />
      <Box><Button variant="outlined" disabled={!employee || !reason.trim() || save.isPending} onClick={() => save.mutate()}>Hand over</Button></Box>
      <ApiErrorAlert error={save.error} />
    </Stack>
  );
}

/** On the Insurance record page. Nothing is fetched until asked for. */
export function IdentityLinkSection({ client }: { client: InsuranceClient }) {
  const [shown, setShown] = useState(false);
  const canView = client.capabilities?.view_crm_links === true;
  const canHandOver = client.capabilities?.hand_over_responsibility === true;
  const links = useQuery({ queryKey: ["insurance", "crm-links", client.id], queryFn: () => insuranceWorkApi.recordLinks(client.id), enabled: shown && canView, retry: false });
  // Only what the server says this user may do is offered; the server still checks every call.
  if (!canView && !canHandOver) return null;
  return (
    <Box>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>CRM identity links</Typography>
      {canView && !shown && <Button variant="outlined" onClick={() => setShown(true)}>Show CRM links (Insurance verifiers)</Button>}
      {links.isError && <ApiErrorAlert error={links.error} />}
      {shown && links.data && <CrmLinkList links={links.data} onRevoked={() => void links.refetch()} />}
      {canHandOver && <HandOver client={client} />}
    </Box>
  );
}
