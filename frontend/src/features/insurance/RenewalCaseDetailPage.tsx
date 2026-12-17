/** One renewal case (one policy term). The server decides every rule; the buttons only reflect
 * them: only the assignee or an Insurance Manager changes the case, Not applicable and
 * reassignment are for Insurance Managers, Renewed is recorded on the policy (new term), and
 * completing the linked task never renews anything. */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Paper, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useState, type ReactNode } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { formatAmount, formatDate } from "./clientPolicyLabels";
import { Facts, HistoryList, PageLoading, SuccessNote } from "./ClientPolicyShared";
import {
  CASE_EVENT_LABEL, CASE_STATUS_LABEL, CLIENT_RESPONSE_LABEL, NEXT_STATUSES, type ClientResponse, type ManualOutcome,
  type OpenCaseStatus, type RenewalCaseDetail,
} from "./renewalApi";
import {
  useCancelRenewalFollowUp, useCloseRenewalCase, useCompleteRenewalFollowUp, useRecordContact, useReassignRenewalCase,
  useRenewalAssignees, useRenewalCase, useRenewalManager, useReopenRenewalCase, useScheduleRenewalFollowUp,
  useUpdateRenewalCase,
} from "./renewalQueries";
import { CaseStatusChip } from "./RenewalDashboardPage";

type Kind = "contact" | "update" | "followup" | "outcome" | "reopen" | "reassign" | null;

function FormDialog({ title, submitLabel, pending, error, onSubmit, onClose, children }: {
  title: string; submitLabel: string; pending: boolean; error: unknown; onSubmit: () => void; onClose: () => void; children: ReactNode;
}) {
  return (
    <Dialog open onClose={pending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="case-dialog-title">
      <DialogTitle id="case-dialog-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {children}
          <ApiErrorAlert error={error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={pending}>Cancel</Button>
        <Button variant="contained" onClick={onSubmit} disabled={pending}>{submitLabel}</Button>
      </DialogActions>
    </Dialog>
  );
}

const RESPONSES = Object.entries(CLIENT_RESPONSE_LABEL) as [ClientResponse, string][];

function ContactDialog({ c, onDone, onClose }: { c: RenewalCaseDetail; onDone: (m: string) => void; onClose: () => void }) {
  const save = useRecordContact(c.id);
  const [response, setResponse] = useState<ClientResponse | "">("");
  const [note, setNote] = useState("");
  const [status, setStatus] = useState<OpenCaseStatus | "">("");
  const [missing, setMissing] = useState(false);
  const submit = () => {
    if (!response) { setMissing(true); return; }
    save.mutate({ version: c.version, client_response: response, note: note.trim(), status: status || null },
      { onSuccess: () => onDone("Contact recorded.") });
  };
  const choices = NEXT_STATUSES[c.status as OpenCaseStatus] ?? [];
  return (
    <FormDialog title="Record client contact" submitLabel="Save contact" pending={save.isPending} error={save.error} onSubmit={submit} onClose={onClose}>
      <TextField select required label="Client response" value={response} error={missing} helperText={missing ? "Choose the client's response." : " "}
        onChange={(e) => { setResponse(e.target.value as ClientResponse); setMissing(false); }}>
        {RESPONSES.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}
      </TextField>
      <TextField select label="New status" value={status} onChange={(e) => setStatus(e.target.value as OpenCaseStatus | "")}
        helperText={c.status === "PENDING" ? "Leave as is: a pending case becomes Contacted." : "Leave as is to keep the current status."}>
        <MenuItem value="">Keep as is</MenuItem>
        {choices.map((s) => <MenuItem key={s} value={s}>{CASE_STATUS_LABEL[s]}</MenuItem>)}
      </TextField>
      <TextField label="Note" multiline minRows={2} value={note} onChange={(e) => setNote(e.target.value)} />
    </FormDialog>
  );
}

function UpdateDialog({ c, onDone, onClose }: { c: RenewalCaseDetail; onDone: (m: string) => void; onClose: () => void }) {
  const save = useUpdateRenewalCase(c.id);
  const [status, setStatus] = useState<OpenCaseStatus>(c.status as OpenCaseStatus);
  const [quote, setQuote] = useState(c.quotation_amount ?? "");
  const [remarks, setRemarks] = useState(c.remarks);
  const submit = () => {
    const input: Parameters<typeof save.mutate>[0] = { version: c.version };
    if (status !== c.status) input.status = status;
    if ((quote.trim() || null) !== (c.quotation_amount ?? null)) input.quotation_amount = quote.trim() || null;
    if (remarks !== c.remarks) input.remarks = remarks;
    save.mutate(input, { onSuccess: () => onDone("Renewal case updated.") });
  };
  const choices: OpenCaseStatus[] = [c.status as OpenCaseStatus, ...(NEXT_STATUSES[c.status as OpenCaseStatus] ?? [])];
  return (
    <FormDialog title="Update renewal progress" submitLabel="Save" pending={save.isPending} error={save.error} onSubmit={submit} onClose={onClose}>
      <TextField select label="Status" value={status} onChange={(e) => setStatus(e.target.value as OpenCaseStatus)}>
        {choices.map((s) => <MenuItem key={s} value={s}>{CASE_STATUS_LABEL[s]}</MenuItem>)}
      </TextField>
      <TextField label="Quotation amount (₹)" value={quote} onChange={(e) => setQuote(e.target.value)}
        helperText="Required before marking the quotation sent. E.g. 26,500 or 1.2 lakh." />
      <TextField label="Remarks" multiline minRows={2} value={remarks} onChange={(e) => setRemarks(e.target.value)} />
    </FormDialog>
  );
}

function FollowUpDialog({ c, onDone, onClose }: { c: RenewalCaseDetail; onDone: (m: string) => void; onClose: () => void }) {
  const save = useScheduleRenewalFollowUp(c.id);
  const [day, setDay] = useState("");
  const [notes, setNotes] = useState("");
  const submit = () => save.mutate({ version: c.version, scheduled_on: day, notes: notes.trim() },
    { onSuccess: () => onDone("Follow-up scheduled.") });
  return (
    <FormDialog title="Schedule a follow-up" submitLabel="Schedule" pending={save.isPending} error={save.error} onSubmit={submit} onClose={onClose}>
      <TextField required type="date" label="Follow-up date" value={day} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => setDay(e.target.value)} />
      <TextField label="Notes" multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
    </FormDialog>
  );
}

function OutcomeDialog({ c, manager, onDone, onClose }: { c: RenewalCaseDetail; manager: boolean; onDone: (m: string) => void; onClose: () => void }) {
  const save = useCloseRenewalCase(c.id);
  const [outcome, setOutcome] = useState<ManualOutcome>("DECLINED");
  const [reason, setReason] = useState("");
  const [missing, setMissing] = useState(false);
  const submit = () => {
    if (!reason.trim()) { setMissing(true); return; }
    save.mutate({ version: c.version, outcome, reason: reason.trim() }, { onSuccess: () => onDone(`Marked ${CASE_STATUS_LABEL[outcome].toLowerCase()}.`) });
  };
  return (
    <FormDialog title="Record the outcome" submitLabel="Record outcome" pending={save.isPending} error={save.error} onSubmit={submit} onClose={onClose}>
      <Alert severity="info">A renewal is recorded on the policy (new term), not here.</Alert>
      <TextField select label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as ManualOutcome)}>
        <MenuItem value="DECLINED">Declined (client refused)</MenuItem>
        <MenuItem value="LOST">Lost (renewed elsewhere / no reply)</MenuItem>
        {manager && <MenuItem value="NOT_APPLICABLE">Not applicable (excluded from KPIs)</MenuItem>}
      </TextField>
      <TextField required label="Reason" multiline minRows={2} value={reason} error={missing} helperText={missing ? "Enter the reason." : " "}
        onChange={(e) => { setReason(e.target.value); setMissing(false); }} />
    </FormDialog>
  );
}

function ReasonDialog({ title, submitLabel, mutation, extra, onSubmit, onClose }: {
  title: string; submitLabel: string; mutation: { isPending: boolean; error: unknown }; extra?: ReactNode;
  onSubmit: (reason: string) => void; onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [missing, setMissing] = useState(false);
  return (
    <FormDialog title={title} submitLabel={submitLabel} pending={mutation.isPending} error={mutation.error}
      onSubmit={() => (reason.trim() ? onSubmit(reason.trim()) : setMissing(true))} onClose={onClose}>
      {extra}
      <TextField required label="Reason" multiline minRows={2} value={reason} error={missing} helperText={missing ? "Enter the reason." : " "}
        onChange={(e) => { setReason(e.target.value); setMissing(false); }} />
    </FormDialog>
  );
}

function ReassignDialog({ c, onDone, onClose }: { c: RenewalCaseDetail; onDone: (m: string) => void; onClose: () => void }) {
  const save = useReassignRenewalCase(c.id);
  const people = useRenewalAssignees(true);
  const [employee, setEmployee] = useState("");
  return (
    <ReasonDialog title={c.assigned_to ? "Reassign renewal case" : "Assign renewal case"} submitLabel={c.assigned_to ? "Reassign" : "Assign"} mutation={save}
      onClose={onClose}
      onSubmit={(reason) => employee && save.mutate({ version: c.version, employee: Number(employee), reason },
        { onSuccess: (d) => onDone(`Assigned to ${d.assigned_to?.full_name ?? "the employee"}.`) })}
      extra={(
        <TextField select required label="Employee" value={employee} onChange={(e) => setEmployee(e.target.value)}
          helperText="Active employees with Insurance access. The case, its task and open follow-ups move together.">
          {(people.data ?? []).filter((p) => p.id !== c.assigned_to?.id).map((p) => (
            <MenuItem key={p.id} value={String(p.id)}>{p.full_name}{p.department ? ` · ${p.department}` : ""}</MenuItem>
          ))}
        </TextField>
      )} />
  );
}

function FollowUps({ c, canUpdate, onDone }: { c: RenewalCaseDetail; canUpdate: boolean; onDone: (m: string) => void }) {
  const complete = useCompleteRenewalFollowUp(c.id);
  const cancel = useCancelRenewalFollowUp(c.id);
  const [acting, setActing] = useState<{ id: number; kind: "complete" | "cancel" } | null>(null);
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Follow-ups</Typography>
      <TableContainer>
        <Table size="small" aria-label="Renewal follow-ups">
          <TableHead><TableRow>{["Date", "Notes", "Status", "Assigned to", "Outcome", ""].map((h) => <TableCell key={h}>{h}</TableCell>)}</TableRow></TableHead>
          <TableBody>
            {c.follow_ups.map((f) => (
              <TableRow key={f.id}>
                <TableCell>{formatDate(f.scheduled_on)}</TableCell>
                <TableCell>{f.notes || "—"}</TableCell>
                <TableCell>{f.is_missed ? "Missed" : f.status === "SCHEDULED" ? "Scheduled" : f.status === "COMPLETED" ? `Done ${formatDate(f.completed_on)}` : "Cancelled"}</TableCell>
                <TableCell>{f.assigned_to?.full_name ?? "—"}</TableCell>
                <TableCell>{f.outcome || "—"}</TableCell>
                <TableCell>
                  {canUpdate && f.status === "SCHEDULED" && (
                    <Stack direction="row" spacing={1}>
                      <Button size="small" onClick={() => setActing({ id: f.id, kind: "complete" })}>Mark done</Button>
                      <Button size="small" color="inherit" onClick={() => setActing({ id: f.id, kind: "cancel" })}>Cancel</Button>
                    </Stack>
                  )}
                </TableCell>
              </TableRow>
            ))}
            {c.follow_ups.length === 0 && <TableRow><TableCell colSpan={6}>No follow-ups scheduled.</TableCell></TableRow>}
          </TableBody>
        </Table>
      </TableContainer>
      {acting?.kind === "complete" && (
        <ReasonDialog title="Complete the follow-up" submitLabel="Mark done" mutation={complete} onClose={() => setActing(null)}
          onSubmit={(outcome) => complete.mutate({ followUpId: acting.id, outcome }, { onSuccess: () => { setActing(null); onDone("Follow-up completed."); } })} />
      )}
      {acting?.kind === "cancel" && (
        <ReasonDialog title="Cancel the follow-up" submitLabel="Cancel follow-up" mutation={cancel} onClose={() => setActing(null)}
          onSubmit={(reason) => cancel.mutate({ followUpId: acting.id, reason }, { onSuccess: () => { setActing(null); onDone("Follow-up cancelled."); } })} />
      )}
    </Paper>
  );
}

export function RenewalCaseDetailPage() {
  const id = Number(useParams().id);
  const query = useRenewalCase(id);
  const managerQuery = useRenewalManager();
  const manager = managerQuery.data === true;
  const reopen = useReopenRenewalCase(id);
  const [dialog, setDialog] = useState<Kind>(null);
  const [message, setMessage] = useState<string | null>(null);
  const done = (m: string) => { setDialog(null); setMessage(m); };

  if (query.isLoading) return <PageLoading label="Loading renewal case" />;
  if (query.isError || !query.data) return <ApiErrorAlert error={query.error} />;
  const c = query.data;
  const canUpdate = c.can_update;
  const reopenable = (c.status === "DECLINED" || c.status === "LOST") ? canUpdate : c.status === "NOT_APPLICABLE" && manager;

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow={`Insurance · renewal case #${c.id}`} title={`${c.policy.client_name} · ${c.term.policy_number}`}
        subtitle={`${c.policy.company_name} · ${c.policy.insurance_type_display} · expires ${formatDate(c.due_date)}`}
        actions={<Button component={RouterLink} to="/insurance/renewals">Back to renewals</Button>} />
      <SuccessNote message={message} onClose={() => setMessage(null)} />
      {c.is_overdue && <Alert severity="error">Overdue: the policy expired {-c.days_to_expiry} day(s) ago and the renewal is still open.</Alert>}
      {!c.assigned_to && c.is_open && <Alert severity="warning">No employee is assigned. {manager ? "Assign one below." : "An Insurance Manager will assign it."}</Alert>}
      {!canUpdate && c.is_open && c.assigned_to && <Alert severity="info">Only {c.assigned_to.full_name} or an Insurance Manager can update this case.</Alert>}
      <Paper sx={{ p: 2 }}>
        <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap", mb: 2 }}>
          {c.is_open && canUpdate && (
            <>
              <Button variant="contained" onClick={() => setDialog("contact")}>Record contact</Button>
              <Button onClick={() => setDialog("update")}>Update progress</Button>
              <Button onClick={() => setDialog("followup")}>Schedule follow-up</Button>
              <Button component={RouterLink} to={`/insurance/policies/${c.policy.id}`}>Record renewal on the policy</Button>
              <Button color="error" onClick={() => setDialog("outcome")}>Record outcome</Button>
            </>
          )}
          {c.is_open && manager && <Button onClick={() => setDialog("reassign")}>{c.assigned_to ? "Reassign" : "Assign"}</Button>}
          {reopenable && <Button onClick={() => setDialog("reopen")}>Reopen</Button>}
        </Stack>
        <Facts rows={[
          ["Status", <CaseStatusChip key="s" status={c.status} overdue={c.is_overdue} />],
          ["Policy", <Link key="p" component={RouterLink} to={`/insurance/policies/${c.policy.id}`}>{c.term.policy_number} (term #{c.term.sequence})</Link>],
          ["Expiry date", `${formatDate(c.due_date)}${c.is_open ? ` · ${c.days_to_expiry >= 0 ? `${c.days_to_expiry} day(s) left` : `${-c.days_to_expiry} day(s) overdue`}` : ""}`],
          ["Expiring premium", `${formatAmount(c.term.premium_amount)} (${c.term.premium_frequency.toLowerCase().replace("_", "-")})`],
          ["Assigned to", c.assigned_to?.full_name ?? "Unassigned"],
          ["Client response", c.client_response ? CLIENT_RESPONSE_LABEL[c.client_response] : "—"],
          ["Last contact", c.last_contact_at ? <DateTimeText key="l" value={c.last_contact_at} /> : "—"],
          ["Quotation", c.quotation_amount ? formatAmount(c.quotation_amount) : "—"],
          ["Next follow-up", formatDate(c.next_follow_up_on)],
          ["Remarks", c.remarks || "—"],
          ["Task", c.task_id ? <Link key="t" component={RouterLink} to={`/tasks/${c.task_id}`}>Task #{c.task_id} ({c.task_status?.toLowerCase().replace("_", " ")})</Link> : "—"],
          ...(c.is_open ? [] : [
            ["Outcome", `${CASE_STATUS_LABEL[c.status]}${c.close_reason ? `: ${c.close_reason}` : ""}`],
            ["Recorded", c.closed_at ? <span key="c">{c.closed_by_name ?? "—"}, <DateTimeText value={c.closed_at} /></span> : "—"],
            ["Outcome owner", c.outcome_owner?.full_name ?? "Unassigned"],
          ] as [string, ReactNode][]),
          ...(c.renewal_term ? [
            ["Renewed on", formatDate(c.renewed_on)],
            ["New term", `${c.renewal_term.policy_number}: ${formatDate(c.renewal_term.start_date)} to ${formatDate(c.renewal_term.expiry_date)}`],
          ] as [string, ReactNode][] : []),
        ]} />
      </Paper>
      <FollowUps c={c} canUpdate={canUpdate && c.is_open} onDone={setMessage} />
      <HistoryList label="Renewal case history" rows={c.events} eventLabels={CASE_EVENT_LABEL} loading={false} error={null} />
      {dialog === "contact" && <ContactDialog c={c} onDone={done} onClose={() => setDialog(null)} />}
      {dialog === "update" && <UpdateDialog c={c} onDone={done} onClose={() => setDialog(null)} />}
      {dialog === "followup" && <FollowUpDialog c={c} onDone={done} onClose={() => setDialog(null)} />}
      {dialog === "outcome" && <OutcomeDialog c={c} manager={manager} onDone={done} onClose={() => setDialog(null)} />}
      {dialog === "reassign" && <ReassignDialog c={c} onDone={done} onClose={() => setDialog(null)} />}
      {dialog === "reopen" && (
        <ReasonDialog title="Reopen the renewal" submitLabel="Reopen" mutation={reopen} onClose={() => setDialog(null)}
          onSubmit={(reason) => reopen.mutate({ version: c.version, reason }, { onSuccess: () => done("Renewal reopened.") })} />
      )}
    </Stack>
  );
}
