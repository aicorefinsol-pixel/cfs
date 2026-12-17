/** Leave Management phase 4: the reviewers' screen. Each tab appears only when the server's access
 * answer says this person holds that authority: the requests I may review, every request (read-only),
 * the escalations (resolving one NEVER approves a request) and the reminder calendar. */
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Radio,
  RadioGroup, Stack, Tab, Table, TableBody, TableCell, TableHead, TableRow, Tabs, TextField, Typography,
} from "@mui/material";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { StatusChip } from "./MyLeavePage";
import { RequestDecisionDialog } from "./RequestDecisionDialog";
import {
  CATEGORY_LABEL, moduleOff, NOTICE_LABEL, requestApi, useAllRequests, useEscalations, useReminderSettings,
  useRequestAccess, useRequestMutation, useReviewQueue, type ReminderMode, type RequestAccess, type ReviewRow,
} from "./requestApi";

function RequestsTable({ rows, label, onOpen }: { rows: ReviewRow[]; label: string; onOpen: (id: number) => void }) {
  if (rows.length === 0) return <Typography color="text.secondary">No requests to show.</Typography>;
  return (
    <Box sx={{ overflowX: "auto" }}>
      <Table size="small" aria-label={label}>
        <TableHead><TableRow>
          <TableCell>Request</TableCell><TableCell>Employee</TableCell><TableCell>Applicant</TableCell><TableCell>Type</TableCell>
          <TableCell>Dates</TableCell><TableCell>Days</TableCell><TableCell>Notice</TableCell><TableCell>Status</TableCell><TableCell />
        </TableRow></TableHead>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.id} aria-label={`Request ${r.id} of ${r.employee_name}`}>
              <TableCell>{r.id}</TableCell><TableCell>{r.employee_name}</TableCell>
              <TableCell>{CATEGORY_LABEL[r.applicant_category] ?? r.applicant_category}</TableCell>
              <TableCell>{r.leave_type_code}</TableCell>
              <TableCell>{r.first_date === r.last_date ? r.first_date : `${r.first_date} to ${r.last_date}`}</TableCell>
              <TableCell>{r.total_days}</TableCell>
              <TableCell>
                {r.notice_class === "NORMAL" ? NOTICE_LABEL.NORMAL : <Chip size="small" color="warning" label={NOTICE_LABEL[r.notice_class] ?? r.notice_class} />}
                {r.beyond_leaving_date && <Chip size="small" color="error" sx={{ ml: 0.5 }} label="After last working day" />}
                {r.category_flags.length > 0 && <Chip size="small" color="warning" sx={{ ml: 0.5 }} label="Classification flag" />}
              </TableCell>
              <TableCell><StatusChip status={r.status} /></TableCell>
              <TableCell><Button size="small" aria-label={`Open request ${r.id}`} onClick={() => onOpen(r.id)}>Open</Button></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Box>
  );
}

function PendingTab({ onOpen }: { onOpen: (id: number) => void }) {
  const queue = useReviewQueue();
  return (
    <Stack spacing={2}>
      <ApiErrorAlert error={queue.error} />
      <RequestsTable rows={queue.data ?? []} label="Requests waiting for my review" onOpen={onOpen} />
    </Stack>
  );
}

function AllTab({ onOpen }: { onOpen: (id: number) => void }) {
  const [status, setStatus] = useState("");
  const all = useAllRequests(status);
  return (
    <Stack spacing={2}>
      <TextField select size="small" label="Status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ maxWidth: 240 }}>
        <MenuItem value="">Every status</MenuItem>
        {["SUBMITTED", "APPROVED", "REJECTED", "WITHDRAWN", "PARTIALLY_REVOKED", "REVOKED", "COMPLETED"].map((s) => <MenuItem key={s} value={s}>{s}</MenuItem>)}
      </TextField>
      <ApiErrorAlert error={all.error} />
      <RequestsTable rows={all.data ?? []} label="All leave requests" onOpen={onOpen} />
    </Stack>
  );
}

function EscalationsTab({ canResolve }: { canResolve: boolean }) {
  const list = useEscalations("OPEN");
  const [target, setTarget] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const resolve = useRequestMutation((v: { id: number; note: string }) => requestApi.resolve(v.id, v.note));
  const close = () => { setTarget(null); setNote(""); resolve.reset(); };
  return (
    <Stack spacing={2}>
      <Alert severity="info">
        These requests are waiting because no eligible reviewer is configured. Resolving an escalation only records what was done: it
        never approves or rejects the request and gives the resolver no review authority.
      </Alert>
      <ApiErrorAlert error={list.error} />
      {(list.data ?? []).length === 0 ? (
        <Typography color="text.secondary">No open escalations.</Typography>
      ) : (
        <Table size="small" aria-label="Open escalations">
          <TableHead><TableRow><TableCell>Request</TableCell><TableCell>Applicant</TableCell><TableCell>Dates</TableCell><TableCell>Opened</TableCell><TableCell /></TableRow></TableHead>
          <TableBody>
            {(list.data ?? []).map((e) => (
              <TableRow key={e.id} aria-label={`Escalation ${e.id}`}>
                <TableCell>{e.request_id}</TableCell>
                <TableCell>{e.employee_name} ({CATEGORY_LABEL[e.applicant_category] ?? e.applicant_category})</TableCell>
                <TableCell>{e.leave_type_code} {e.first_date === e.last_date ? e.first_date : `${e.first_date} to ${e.last_date}`}</TableCell>
                <TableCell>{e.opened_at.slice(0, 10)}</TableCell>
                <TableCell>{canResolve && <Button size="small" aria-label={`Resolve escalation ${e.id}`} onClick={() => setTarget(e.id)}>Resolve</Button>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {target !== null && (
        <Dialog open onClose={close} fullWidth maxWidth="sm" aria-labelledby="leave-dlg-rev-1">
          <DialogTitle id="leave-dlg-rev-1">Resolve escalation {target}</DialogTitle>
          <DialogContent>
            <Stack spacing={2} sx={{ mt: 1 }}>
              <Alert severity="warning">Resolving does not approve the request. It stays pending until an eligible reviewer decides it.</Alert>
              <ApiErrorAlert error={resolve.error} />
              <TextField label="What was done" required multiline minRows={2} value={note} onChange={(e) => setNote(e.target.value)} />
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button onClick={close}>Cancel</Button>
            <Button variant="contained" disabled={note.trim() === "" || resolve.isPending}
              onClick={() => resolve.mutate({ id: target, note: note.trim() }, { onSuccess: close })}>Record as resolved</Button>
          </DialogActions>
        </Dialog>
      )}
    </Stack>
  );
}

function SettingsTab() {
  const settings = useReminderSettings();
  const change = useRequestMutation(requestApi.setMode);
  const mode = change.data?.reminder_mode ?? settings.data?.reminder_mode ?? "ALL_DAYS";
  return (
    <Stack spacing={2}>
      <Typography>Pending requests are reminded about once a day at 10:00 AM IST. Choose which days count.</Typography>
      <ApiErrorAlert error={settings.error ?? change.error} />
      <RadioGroup aria-label="Reminder calendar" value={mode} onChange={(e) => change.mutate(e.target.value as ReminderMode)}>
        <FormControlLabel value="ALL_DAYS" control={<Radio />} label="Every calendar day (including weekends and holidays)" />
        <FormControlLabel value="WORKING_DAYS" control={<Radio />} label="Working days only" />
      </RadioGroup>
    </Stack>
  );
}

function Tabbed({ access }: { access: RequestAccess }) {
  const tabs = [
    access.can_review && "pending", access.can_view_all && "all",
    access.can_view_escalations && "escalations", access.can_configure_reminders && "settings",
  ].filter(Boolean) as string[];
  const [picked, setPicked] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const [open, setOpenState] = useState<number | null>(() => Number(params.get("request")) || null);
  const setOpen = (id: number | null) => {
    setOpenState(id);
    if (id === null && params.has("request")) setParams({}, { replace: true });
  };
  const tab = picked && tabs.includes(picked) ? picked : tabs[0];
  const label: Record<string, string> = { pending: "Pending my review", all: "All requests", escalations: "Escalations", settings: "Settings" };
  if (!tab) return <Typography color="text.secondary">You have no leave review authority.</Typography>;
  return (
    <>
      <Tabs value={tab} onChange={(_, v: string) => setPicked(v)} aria-label="Leave review sections">
        {tabs.map((t) => <Tab key={t} value={t} label={label[t]} />)}
      </Tabs>
      <Box sx={{ pt: 2 }}>
        {tab === "pending" && <PendingTab onOpen={setOpen} />}
        {tab === "all" && <AllTab onOpen={setOpen} />}
        {tab === "escalations" && <EscalationsTab canResolve={access.can_resolve_escalations} />}
        {tab === "settings" && <SettingsTab />}
      </Box>
      {open !== null && <RequestDecisionDialog id={open} access={access} onClose={() => setOpen(null)} />}
    </>
  );
}

export function ReviewQueuePage() {
  const access = useRequestAccess();
  if (access.isLoading) return null;
  if (access.error && moduleOff(access.error)) return <Typography component="h1" variant="h2">Leave review is not available</Typography>;
  const a = access.data;
  if (!a || !(a.can_review || a.can_view_all || a.can_view_escalations || a.can_configure_reminders || a.can_revoke)) {
    return <Typography component="h1" variant="h2">You have no leave review authority</Typography>;
  }
  return (
    <Stack spacing={3} component="section" aria-label="Leave review">
      <Typography variant="h2" component="h1">Leave review</Typography>
      <Tabbed access={a} />
    </Stack>
  );
}
