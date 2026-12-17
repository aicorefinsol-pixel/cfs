/** Leave Management phase 2: employee entitlements. HR (enter permission) prepares an entitlement; a
 * DIFFERENT authorised Admin (verify permission) verifies or rejects it. Until it is verified an
 * entitlement is worth zero paid days. Write buttons exist only for the matching permission and
 * are disabled, with the reason, for the person who prepared or edited the entitlement or who is
 * the employee concerned (a convenience: the server and the database enforce it). */
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  List, ListItem, ListItemText, MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useState } from "react";

import { PERM } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useLeaveMutation } from "./api";
import { EntitlementDialog, type EntitlementDialogMode } from "./EntitlementDialog";
import {
  entitlementActionLabel, entitlementApi, KIND_LABEL, LIFECYCLE_LABEL, METHOD_LABEL, useEntitlementHistory, useEntitlements,
  type Entitlement,
} from "./entitlementApi";
import { ReasonDialog, ServerProblems } from "./LifecycleDialogs";

const CHIP_COLOR: Record<Entitlement["lifecycle"], "default" | "success" | "warning" | "error"> = {
  AWAITING_VERIFICATION: "warning", CURRENT: "success", SUPERSEDED: "default", REVOKED: "error", REJECTED: "error",
};

function DecisionDialog({ entitlement, kind, onClose }: { entitlement: Entitlement; kind: "verify" | "reject"; onClose: () => void }) {
  const [text, setText] = useState("");
  const mutation = useLeaveMutation<void, unknown>(
    () => kind === "verify"
      ? entitlementApi.verify(entitlement.id, entitlement.facts_digest, text.trim())
      : entitlementApi.reject(entitlement.id, text.trim(), entitlement.facts_digest),
    onClose,
  );
  const verifying = kind === "verify";
  return (
    <Dialog open onClose={() => { mutation.reset(); onClose(); }} fullWidth maxWidth="sm" aria-labelledby="entitlement-decision-title">
      <DialogTitle id="entitlement-decision-title">{verifying ? "Verify" : "Reject"} the entitlement of {entitlement.employee_name}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <DialogContentText component="div">
            <div>{entitlement.leave_type_name}, leave year {entitlement.year_start} to {entitlement.year_end}</div>
            <div>{KIND_LABEL[entitlement.kind]}: <strong>{entitlement.days} days</strong> ({METHOD_LABEL[entitlement.method]}), from {entitlement.effective_from}, policy version {entitlement.policy_version_number}</div>
            {entitlement.reason && <div>Reason: {entitlement.reason}</div>}
            {entitlement.evidence && <div>Evidence: {entitlement.evidence}</div>}
            <div>Prepared by {entitlement.created_by_name}{entitlement.editor_names.length > 1 ? ` (edited by ${entitlement.editor_names.slice(1).join(", ")})` : ""}</div>
          </DialogContentText>
          {entitlement.warnings.map((w) => <Alert key={w} severity="warning">{w}</Alert>)}
          {verifying && <Alert severity="info">You are verifying exactly the values shown here. If the entitlement was edited meanwhile, the server refuses and you review it again.</Alert>}
          <ServerProblems error={mutation.error} skip={["reason", "note"]} />
          <TextField label={verifying ? "Note (optional)" : "Reason"} value={text} onChange={(e) => setText(e.target.value)} multiline minRows={2} required={!verifying} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={() => { mutation.reset(); onClose(); }}>Cancel</Button>
        <Button variant="contained" color={verifying ? "primary" : "error"} disabled={mutation.isPending || (!verifying && text.trim() === "")} onClick={() => mutation.mutate()}>
          {verifying ? "Verify" : "Reject"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function RevokeDialog({ entitlement, onClose }: { entitlement: Entitlement; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [evidence, setEvidence] = useState("");
  const mutation = useLeaveMutation<void, unknown>(() => entitlementApi.revoke(entitlement.id, reason.trim(), evidence.trim()), onClose);
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="entitlement-revoke-title">
      <DialogTitle id="entitlement-revoke-title">Revoke the entitlement of {entitlement.employee_name}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <DialogContentText>A revocation is a new entry that takes the paid entitlement back to zero once a different authorised user verifies it. The current entitlement stays in force until then.</DialogContentText>
          <ServerProblems error={mutation.error} skip={["reason", "evidence"]} />
          <TextField label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} required />
          <TextField label="Evidence or reference" value={evidence} onChange={(e) => setEvidence(e.target.value)} required />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color="warning" disabled={mutation.isPending || reason.trim() === "" || evidence.trim() === ""} onClick={() => mutation.mutate()}>Start revocation</Button>
      </DialogActions>
    </Dialog>
  );
}

function EntitlementHistory({ id, title, onClose }: { id: number | null; title: string; onClose: () => void }) {
  const history = useEntitlementHistory(id);
  const entries = history.data ?? [];
  return (
    <Dialog open={id !== null} onClose={onClose} fullWidth maxWidth="md" aria-labelledby="entitlement-history-title">
      <DialogTitle id="entitlement-history-title">{title}</DialogTitle>
      <DialogContent>
        <ApiErrorAlert error={history.error} />
        {history.isLoading && <CircularProgress size={20} aria-label="Loading history" />}
        {!history.isLoading && !history.error && entries.length === 0 && <Alert severity="info">No history entries yet.</Alert>}
        <List aria-label="History entries" dense>
          {entries.map((h) => (
            <ListItem key={h.id} disableGutters>
              <ListItemText primary={entitlementActionLabel(h.action)} secondary={<><DateTimeText value={h.occurred_at} />{h.actor && ` · ${h.actor}`}</>} />
            </ListItem>
          ))}
        </List>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

type Open =
  | { kind: "dialog"; mode: EntitlementDialogMode; row?: Entitlement }
  | { kind: "decision"; mode: "verify" | "reject"; row: Entitlement }
  | { kind: "discard" | "revoke"; row: Entitlement }
  | null;

const STATUS_FILTERS = [
  { value: "", label: "All" }, { value: "DRAFT", label: "Awaiting verification" },
  { value: "VERIFIED", label: "Verified" }, { value: "REJECTED", label: "Rejected" },
];

export function EntitlementsPage() {
  const { hasPerm } = useAuth();
  const canEnter = hasPerm(PERM.enterEmployeeEntitlement);
  const canVerify = hasPerm(PERM.verifyEmployeeEntitlement);
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<Open>(null);
  const [historyId, setHistoryId] = useState<number | null>(null);
  const list = useEntitlements({ status: status || undefined });
  const close = () => setOpen(null);
  const rows = list.data ?? [];

  const blocked = (r: Entitlement) => r.you_are_the_employee
    ? "You cannot enter or decide your own entitlement."
    : r.you_prepared_or_edited ? "A different authorised user must decide this: you prepared or edited it." : "";

  return (
    <Stack spacing={3} component="section" aria-label="Leave entitlements">
      <Typography variant="h2" component="h1">Leave entitlements</Typography>
      <Typography color="text.secondary">
        HR enters an employee's entitlement; a different authorised Admin verifies it. An entitlement that is not verified is worth zero paid days.
        Annual and monthly values come from the leave policy in force on the effective date; a joiner receives the full annual entitlement from the
        joining date, and nothing is pro-rated.
      </Typography>
      <ApiErrorAlert error={list.error} />
      <Stack direction="row" spacing={2} alignItems="center" justifyContent="space-between" useFlexGap sx={{ flexWrap: "wrap" }}>
        <TextField select size="small" label="Show" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ minWidth: 220 }}>
          {STATUS_FILTERS.map((f) => <MenuItem key={f.value} value={f.value}>{f.label}</MenuItem>)}
        </TextField>
        {canEnter && <Button variant="contained" size="small" onClick={() => setOpen({ kind: "dialog", mode: "create" })}>New entitlement</Button>}
      </Stack>
      {!list.isLoading && rows.length === 0 && <Alert severity="info">No entitlements to show.</Alert>}
      {rows.length > 0 && (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small" aria-label="Entitlements">
            <TableHead>
              <TableRow>
                <TableCell>Employee</TableCell><TableCell>Leave type</TableCell><TableCell>Leave year</TableCell><TableCell>Entry</TableCell>
                <TableCell>Method</TableCell><TableCell>Days</TableCell><TableCell>Paid days now</TableCell><TableCell>Status</TableCell><TableCell>Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((r) => {
                const why = blocked(r);
                const label = `${r.employee_name} ${r.leave_type_code} entitlement ${r.id}`;
                return (
                  <TableRow key={r.id}>
                    <TableCell>{r.employee_name}{r.employee_code ? ` (${r.employee_code})` : ""}</TableCell>
                    <TableCell>{r.leave_type_code}</TableCell>
                    <TableCell>{r.year_start} to {r.year_end}</TableCell>
                    <TableCell>{KIND_LABEL[r.kind]}<div><Typography variant="caption" color="text.secondary">policy v{r.policy_version_number}, from {r.effective_from}</Typography></div></TableCell>
                    <TableCell>{METHOD_LABEL[r.method]}</TableCell>
                    <TableCell>{r.days}</TableCell>
                    <TableCell>{r.effective_days}</TableCell>
                    <TableCell><Chip size="small" label={LIFECYCLE_LABEL[r.lifecycle]} color={CHIP_COLOR[r.lifecycle]} /></TableCell>
                    <TableCell>
                      <Stack direction="row" spacing={0.5} useFlexGap sx={{ flexWrap: "wrap" }}>
                        {r.status === "DRAFT" && canEnter && <Button size="small" aria-label={`Edit ${label}`} onClick={() => setOpen({ kind: "dialog", mode: "edit", row: r })}>Edit</Button>}
                        {r.status === "DRAFT" && canEnter && <Button size="small" color="error" aria-label={`Discard ${label}`} onClick={() => setOpen({ kind: "discard", row: r })}>Discard</Button>}
                        {r.status === "DRAFT" && canVerify && <Button size="small" disabled={!!why} aria-label={`Verify ${label}`} onClick={() => setOpen({ kind: "decision", mode: "verify", row: r })}>Verify</Button>}
                        {r.status === "DRAFT" && canVerify && <Button size="small" color="error" disabled={!!why} aria-label={`Reject ${label}`} onClick={() => setOpen({ kind: "decision", mode: "reject", row: r })}>Reject</Button>}
                        {r.is_current && canEnter && <Button size="small" aria-label={`Correct ${label}`} onClick={() => setOpen({ kind: "dialog", mode: "correct", row: r })}>Correct</Button>}
                        {r.is_current && canEnter && r.kind !== "REVOCATION" && <Button size="small" color="warning" aria-label={`Revoke ${label}`} onClick={() => setOpen({ kind: "revoke", row: r })}>Revoke</Button>}
                        <Button size="small" aria-label={`View history of ${label}`} onClick={() => setHistoryId(r.id)}>View history</Button>
                      </Stack>
                      {r.status === "DRAFT" && canVerify && why && <Typography variant="caption" color="text.secondary" component="div">{why}</Typography>}
                      {r.status === "REJECTED" && r.decision_note && <Typography variant="caption" color="text.secondary" component="div">Rejected: {r.decision_note}</Typography>}
                      {r.warnings.map((w) => <Typography key={w} variant="caption" color="warning.main" component="div">{w}</Typography>)}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Box>
      )}
      {open?.kind === "dialog" && <EntitlementDialog mode={open.mode} entitlement={open.row} onClose={close} />}
      {open?.kind === "decision" && <DecisionDialog entitlement={open.row} kind={open.mode} onClose={close} />}
      {open?.kind === "revoke" && <RevokeDialog entitlement={open.row} onClose={close} />}
      {open?.kind === "discard" && (
        <ReasonDialog open title={`Discard the draft entitlement of ${open.row.employee_name}`} confirmLabel="Discard draft" color="error" onClose={close}
          intro="Only a draft can be discarded. This cannot be undone." run={(reason) => entitlementApi.discard(open.row.id, reason)} />
      )}
      <EntitlementHistory id={historyId} title="Entitlement history" onClose={() => setHistoryId(null)} />
    </Stack>
  );
}
