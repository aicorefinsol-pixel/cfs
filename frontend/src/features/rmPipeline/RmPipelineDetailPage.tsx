import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { pipelineApi } from "../../api/endpoints";
import { useAuth } from "../../app/AuthProvider";
import { PERM, type PipelineDetail, type PipelineKpiBlock, type PipelineMeeting, type PipelineScoreItem, type PipelineProduct, type PipelineProposal } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { ConvertLeadDialog } from "../clients/ConvertLeadDialog";

const PRODUCTS: PipelineProduct[] = ["SIP", "LUMPSUM", "INSURANCE", "LOAN"];
const RESPONSE_LABEL: Record<PipelineProposal["response"], string> = { PENDING: "Pending", INTERESTED: "Interested", CALLBACK: "Call back", NOT_INTERESTED: "Not interested" };
const LEAD_OUTCOMES = [["CONNECTED_INTERESTED", "Connected - interested"], ["CONNECTED_NOT_INTERESTED", "Connected - not interested"], ["NO_ANSWER", "No answer"], ["BUSY_CALL_BACK", "Busy / call back"], ["WRONG_NUMBER", "Wrong number"], ["SWITCHED_OFF", "Switched off"]] as const;
const LIFECYCLE_LABEL: Record<string, string> = { ACTIVE: "Active", NOT_INTERESTED_PENDING: "Pending closure", NOT_INTERESTED: "Not interested", CONVERTED: "Converted to client", WON: "Won", LOST: "Lost" };
const LIFECYCLE_COLOR: Record<string, "success" | "warning" | "default" | "info"> = { ACTIVE: "info", NOT_INTERESTED_PENDING: "warning", NOT_INTERESTED: "default", CONVERTED: "success", WON: "success", LOST: "default" };
const EVENT_LABEL: Record<string, string> = { GOAL_PLANNING: "Goal planning", MEETING_BOOKED: "Meeting planned", MEETING_HELD: "Meeting held", MEETING_NOT_HELD: "Meeting did not happen", MEETING_RESCHEDULED: "Meeting rescheduled", INTERESTED: "Marked Interested", PROPOSED: "Product proposed", FOLLOWUP: "Follow-up set", CALL: "Call logged", CLOSURE_REQUESTED: "Not Interested requested", CLOSURE_REJECTED: "Not Interested rejected", NOT_INTERESTED: "Not interested", CONVERTED: "Converted to client" };
const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

function useRefresh(id: number) {
  const qc = useQueryClient();
  return async () => {
    await qc.invalidateQueries({ queryKey: ["rm-pipeline-detail", id] }); await qc.invalidateQueries({ queryKey: ["rm-pipeline-scoring", id] }); await qc.invalidateQueries({ queryKey: ["rm-pipeline"] });
    await qc.invalidateQueries({ queryKey: ["my-leads"] }); // Interested / outcomes change the Assigned list
  };
}

function ProposalCard({ p, pipelineId }: { p: PipelineProposal; pipelineId: number }) {
  const refresh = useRefresh(pipelineId);
  const [answer, setAnswer] = useState<"" | "INTERESTED" | "CALLBACK" | "NOT_INTERESTED">("");
  const [objection, setObjection] = useState("");
  const [when, setWhen] = useState("");
  const respond = useMutation({
    mutationFn: () => pipelineApi.respond(p.id, { version: p.version, response: answer, objection, next_followup_at: when ? new Date(when).toISOString() : null }),
    onSuccess: async () => { setAnswer(""); await refresh(); },
  });
  const final = p.response === "INTERESTED" || p.response === "NOT_INTERESTED";
  return (
    <Paper variant="outlined" sx={{ p: 2 }} aria-label={`${p.product} proposal`}>
      <Stack spacing={1}>
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="h3" component="h3">{p.product}</Typography>
          <Chip size="small" label={RESPONSE_LABEL[p.response]} color={p.response === "INTERESTED" ? "success" : p.response === "NOT_INTERESTED" ? "default" : "info"} />
          {p.expected_amount && <Typography variant="body2">Expected ₹{Number(p.expected_amount).toLocaleString("en-IN")}</Typography>}
        </Stack>
        {p.request_id && <Typography variant="body2">Processing request #{p.request_id}: {p.request_status}. Not verified business until its own department verifies it.</Typography>}
        {p.objection && <Typography variant="body2">Reason: {p.objection}</Typography>}
        {!final && (
          <Stack spacing={1}>
            <TextField select size="small" label="Client's answer" value={answer} onChange={(e) => setAnswer(e.target.value as typeof answer)}>
              <MenuItem value="INTERESTED">Interested</MenuItem><MenuItem value="CALLBACK">Call back</MenuItem><MenuItem value="NOT_INTERESTED">Not interested</MenuItem>
            </TextField>
            {answer === "NOT_INTERESTED" && <TextField size="small" label="Reason" value={objection} onChange={(e) => setObjection(e.target.value)} error={!!fieldErr(respond.error, "objection")} helperText={fieldErr(respond.error, "objection")} />}
            {answer === "CALLBACK" && <TextField size="small" type="datetime-local" label="Call back at" value={when} onChange={(e) => setWhen(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} error={!!fieldErr(respond.error, "next_followup_at")} helperText={fieldErr(respond.error, "next_followup_at")} />}
            <ApiErrorAlert error={respond.error} />
            <Box><Button size="small" variant="contained" disabled={!answer || respond.isPending} onClick={() => respond.mutate()}>Record answer</Button></Box>
          </Stack>
        )}
      </Stack>
    </Paper>
  );
}

function LogCall({ d }: { d: PipelineDetail }) {
  const refresh = useRefresh(d.id);
  const lead = d.client_id == null;
  const [outcome, setOutcome] = useState(""); const [notes, setNotes] = useState("");
  const call = useMutation({ mutationFn: () => pipelineApi.call(d.id, { outcome, notes }), onSuccess: async () => { setOutcome(""); setNotes(""); await refresh(); } });
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack spacing={1}>
        <Typography variant="h3" component="h3">Log a call</Typography>
        {lead
          ? <TextField select size="small" label="Call outcome" value={outcome} onChange={(e) => setOutcome(e.target.value)} error={!!fieldErr(call.error, "outcome")} helperText={fieldErr(call.error, "outcome")}>{LEAD_OUTCOMES.map(([v, l]) => <MenuItem key={v} value={v}>{l}</MenuItem>)}</TextField>
          : <TextField size="small" label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value)} />}
        <TextField size="small" multiline label="Notes" value={notes} onChange={(e) => setNotes(e.target.value)} />
        <ApiErrorAlert error={call.error} />
        <Box><Button size="small" variant="contained" disabled={!outcome || call.isPending} onClick={() => call.mutate()}>Save call</Button></Box>
        <Typography variant="caption" color="text.secondary">A call is recorded once. Proposals under this customer never add calls.</Typography>
      </Stack>
    </Paper>
  );
}

function NotInterestedDialog({ d, onClose }: { d: PipelineDetail; onClose: () => void }) {
  const refresh = useRefresh(d.id);
  const [reason, setReason] = useState(""); const [kind, setKind] = useState(""); const [ref, setRef] = useState("");
  const isLead = d.client_id == null;
  const save = useMutation({
    mutationFn: () => pipelineApi.notInterested(d.id, { reason, evidence_kind: kind, evidence_ref: ref }),
    onSuccess: async () => { await refresh(); onClose(); },
  });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>Not Interested</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography variant="body2" color="text.secondary">{isLead ? "This sends a request to Marketing. The lead moves to Pending closure until it is approved; if it is rejected it returns to your Lead pipeline." : "This closes the pipeline item as lost."}</Typography>
        <TextField size="small" required multiline label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} error={!!fieldErr(save.error, "reason")} helperText={fieldErr(save.error, "reason")} />
        {isLead && <TextField select size="small" required label="Evidence of the denial" value={kind} onChange={(e) => setKind(e.target.value)}>
          <MenuItem value="CALL_RECORDING">Call recording</MenuItem><MenuItem value="MESSAGE">Message</MenuItem><MenuItem value="OTHER">Other</MenuItem></TextField>}
        {isLead && <TextField size="small" required label="Evidence reference" value={ref} onChange={(e) => setRef(e.target.value)} />}
        <ApiErrorAlert error={save.error} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button><Button variant="contained" color="warning" disabled={!reason.trim() || save.isPending} onClick={() => save.mutate()}>Submit</Button></DialogActions>
    </Dialog>
  );
}

function CloseClientDialog({ d, initial, onClose }: { d: PipelineDetail; initial: "WON" | "LOST"; onClose: () => void }) {
  const refresh = useRefresh(d.id);
  const [outcome, setOutcome] = useState<"WON" | "LOST" | "">(initial); const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => pipelineApi.closeClientItem(d.id, { outcome: outcome as "WON" | "LOST", reason, version: d.version }),
    onSuccess: async () => { await refresh(); onClose(); },
  });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>Close this client opportunity</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <TextField select size="small" required label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)}>
          <MenuItem value="WON">Won</MenuItem><MenuItem value="LOST">Lost</MenuItem>
        </TextField>
        <TextField size="small" multiline label={outcome === "LOST" ? "Reason (required)" : "Note (optional)"} value={reason} onChange={(e) => setReason(e.target.value)} error={!!fieldErr(save.error, "reason")} helperText={fieldErr(save.error, "reason")} />
        <Typography variant="caption" color="text.secondary">Won is not verified business. Business counts only when its own department verifies the request.</Typography>
        <ApiErrorAlert error={save.error} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!outcome || (outcome === "LOST" && !reason.trim()) || save.isPending} onClick={() => save.mutate()}>Confirm</Button></DialogActions>
    </Dialog>
  );
}

const MEETING_STATUS: Record<string, string> = { SCHEDULED: "Planned", COMPLETED: "Held", CANCELLED: "Cancelled", NOT_HELD: "Did not happen (rescheduled)" };
const toIso = (v: string) => (v ? new Date(v).toISOString() : "");

/** 19 Dec 2026 - Meeting Follow-up: plan a meeting, mark it held, or - if it did not happen - give a new date.
 *  An unsuccessful meeting is never shown as held; every earlier meeting stays in the history below. */
const SCORE_STATUS_LABEL: Record<string, string> = { COUNTED: "Counted", NOT_COUNTED: "Not counted", NO_KPI_RULE: "No KPI rule", NOT_CONFIGURED: "No KPI configured", PLANNED: "Planned - no score" };
const SCORE_STATUS_COLOR: Record<string, "success" | "default" | "warning"> = { COUNTED: "success", NOT_COUNTED: "default", NO_KPI_RULE: "warning", NOT_CONFIGURED: "warning", PLANNED: "default" };
const num = (v: string | number | null | undefined) => (v === null || v === undefined || v === "" ? "-" : String(v));

function KpiLine({ title, kpi, fallback }: { title: string; kpi: PipelineKpiBlock | null; fallback: string }) {
  return (
    <Typography variant="body2">
      <strong>{title}</strong> - {kpi
        ? <>{kpi.label ?? kpi.metric_code}: weight {num(kpi.weight)}, target {num(kpi.target)}, achieved {num(kpi.actual)}, score {num(kpi.score_pct)}%, points earned {num(kpi.points)}{kpi.status_reason ? ` (${kpi.status_reason})` : ""}</>
        : fallback}
    </Typography>
  );
}

function ScoringPanel({ id }: { id: number }) {
  const q = useQuery({ queryKey: ["rm-pipeline-scoring", id], queryFn: () => pipelineApi.scoring(id), enabled: id > 0 });
  if (q.isError) return null;
  const s = q.data;
  if (!s) return null;
  const rows = (items: PipelineScoreItem[], noun: string) => (items.length ? items.map((i) => {
    const st = i.score_status ?? i.status ?? "";
    return (
      <Stack key={`${noun}${i.id}`} direction="row" spacing={1} alignItems="center">
        <Chip size="small" label={SCORE_STATUS_LABEL[st] ?? st} color={SCORE_STATUS_COLOR[st] ?? "default"} />
        <Typography variant="body2">{noun} #{i.id}{i.product ? ` (${i.product})` : ""} - {i.reason}</Typography>
      </Stack>
    );
  }) : <Typography variant="body2" color="text.secondary">No {noun.toLowerCase()} yet.</Typography>);
  return (
    <Paper variant="outlined" sx={{ p: 2 }} aria-label="Performance score">
      <Stack spacing={1}>
        <Typography variant="h3" component="h2">Performance score</Typography>
        <Alert severity="info">{s.note || "Live preview, not your official KRA score."}</Alert>
        {!s.plan_resolved && <Alert severity="warning">{s.plan?.reason || "No KRA plan resolves for you this month, so no points can be shown."}</Alert>}
        <KpiLine title="Log a Call" kpi={s.calls.kpi} fallback="Outbound calls (R08) is not in your plan." />
        {rows(s.calls.items, "Call")}
        <KpiLine title="Meeting Follow-up" kpi={s.meetings.kpi} fallback="Meetings (R11) is not in your plan." />
        {rows(s.meetings.items, "Meeting")}
        <Typography variant="body2"><strong>Product Proposal</strong> - {s.proposals.reason}</Typography>
        {rows(s.proposals.items, "Proposal")}
      </Stack>
    </Paper>
  );
}

function MeetingFollowup({ d }: { d: PipelineDetail }) {
  const refresh = useRefresh(d.id);
  const open = d.stage === "OPEN";
  const planned = (d.meetings ?? []).find((m) => m.status === "SCHEDULED");
  const [start, setStart] = useState(""); const [end, setEnd] = useState(""); const [purpose, setPurpose] = useState("");
  const [mode, setMode] = useState("IN_PERSON"); const [reason, setReason] = useState("");
  const [missing, setMissing] = useState(false);
  const book = useMutation({
    mutationFn: () => pipelineApi.bookMeeting(d.id, { starts_at: toIso(start), ends_at: toIso(end), purpose, mode }),
    onSuccess: async () => { setStart(""); setEnd(""); setPurpose(""); await refresh(); },
  });
  const held = useMutation({ mutationFn: (m: PipelineMeeting) => pipelineApi.meetingHeld(d.id, m.id, m.version), onSuccess: refresh });
  const notHeld = useMutation({
    mutationFn: (m: PipelineMeeting) => pipelineApi.meetingNotHeld(d.id, m.id, { version: m.version, reason, starts_at: toIso(start), ends_at: toIso(end) }),
    onSuccess: async () => { setStart(""); setEnd(""); setReason(""); setMissing(false); await refresh(); },
  });
  const started = !!planned && new Date(planned.starts_at).getTime() <= Date.now();
  const dates = (
    <Box sx={{ display: "grid", gap: 1.5, gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" } }}>
      <TextField size="small" type="datetime-local" label={planned ? "New meeting start" : "Meeting date and time"} value={start} onChange={(e) => setStart(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} error={!!fieldErr(planned ? notHeld.error : book.error, "starts_at")} helperText={fieldErr(planned ? notHeld.error : book.error, "starts_at")} />
      <TextField size="small" type="datetime-local" label="Ends" value={end} onChange={(e) => setEnd(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} error={!!fieldErr(planned ? notHeld.error : book.error, "ends_at")} helperText={fieldErr(planned ? notHeld.error : book.error, "ends_at")} />
    </Box>
  );
  return (
    <Paper variant="outlined" sx={{ p: 2 }} aria-label="Meeting follow-up">
      <Stack spacing={1.5}>
        <Typography variant="h3" component="h3">Meeting Follow-up</Typography>
        <Typography variant="body2" color="text.secondary">A planned meeting sets this item's follow-up date. A meeting that did not happen is never marked held: give the new date and the earlier one stays in the history. Planning, rescheduling or marking a meeting held earns no score by itself; a meeting counts for the KPI only when it is logged as a client activity.</Typography>
        {open && !planned && (
          <Stack spacing={1.5}>
            {dates}
            <TextField size="small" required label="Purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)} error={!!fieldErr(book.error, "purpose")} helperText={fieldErr(book.error, "purpose")} />
            <TextField select size="small" label="Mode" value={mode} onChange={(e) => setMode(e.target.value)}>
              <MenuItem value="IN_PERSON">In person</MenuItem><MenuItem value="VIDEO">Video</MenuItem><MenuItem value="TELEPHONIC">Telephonic</MenuItem>
            </TextField>
            <ApiErrorAlert error={book.error} />
            <Box><Button size="small" variant="contained" disabled={!start || !end || !purpose.trim() || book.isPending} onClick={() => book.mutate()}>Plan meeting</Button></Box>
          </Stack>
        )}
        {open && planned && (
          <Stack spacing={1.5}>
            <Typography variant="body2">Planned: <DateTimeText value={planned.starts_at} /> · {planned.purpose}</Typography>
            {!started && <Typography variant="caption" color="text.secondary">Held or Did not happen can be recorded once the meeting time has passed.</Typography>}
            {started && (
              <Stack spacing={1.5}>
                <Box><Button size="small" variant="contained" disabled={held.isPending} onClick={() => held.mutate(planned)}>Meeting held</Button></Box>
                <ApiErrorAlert error={held.error} />
                <Typography variant="subtitle2">Meeting did not happen? Set a new date</Typography>
                {dates}
                <TextField size="small" required multiline label="Reason it did not happen" value={reason} onChange={(e) => setReason(e.target.value)} error={missing && !reason.trim()} helperText={fieldErr(notHeld.error, "reason")} />
                <ApiErrorAlert error={notHeld.error} />
                <Box><Button size="small" variant="outlined" color="warning" disabled={notHeld.isPending}
                  onClick={() => { if (!reason.trim() || !start || !end) { setMissing(true); return; } notHeld.mutate(planned); }}>Reschedule</Button></Box>
              </Stack>
            )}
          </Stack>
        )}
        {!!(d.meetings ?? []).length && (
          <Box>
            <Typography variant="subtitle2">Meeting history</Typography>
            {(d.meetings ?? []).map((m) => (
              <Typography key={m.id} variant="body2"><DateTimeText value={m.starts_at} /> · {MEETING_STATUS[m.status] ?? m.status}{m.reason ? ` — ${m.reason}` : ""}{m.rescheduled_from ? " (rescheduled)" : ""}</Typography>
            ))}
          </Box>
        )}
      </Stack>
    </Paper>
  );
}

/** One pipeline parent: Log a Call, Meeting Follow-up, then one proposal per product, outcomes and history. */
export function RmPipelineDetailPage() {
  const { hasPerm } = useAuth();
  const id = Number(useParams().id);
  const refresh = useRefresh(id);
  const detail = useQuery({ queryKey: ["rm-pipeline-detail", id], queryFn: () => pipelineApi.detail(id), enabled: id > 0 });
  const [converting, setConverting] = useState(false); const [notInterested, setNotInterested] = useState(false);
  const [product, setProduct] = useState<PipelineProduct | "">(""); const [amount, setAmount] = useState("");
  const [closing, setClosing] = useState<"WON" | "LOST" | null>(null);
  const propose = useMutation({ mutationFn: () => pipelineApi.propose(id, { product: product as PipelineProduct, expected_amount: amount }), onSuccess: async () => { setProduct(""); setAmount(""); await refresh(); } });
  if (detail.isError) return <ApiErrorAlert error={detail.error} />;
  const d = detail.data;
  if (!d) return <Typography>Loading…</Typography>;
  const used = new Set(d.proposals.map((p) => p.product));
  const open = d.stage === "OPEN";
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">{d.name}</Typography>
      <Stack direction="row" spacing={1} alignItems="center" useFlexGap sx={{ flexWrap: "wrap" }}>
        <Chip size="small" label={d.kind === "DM_LEAD" ? "Lead pipeline" : "Client opportunity"} />
        <Chip size="small" color={LIFECYCLE_COLOR[d.lifecycle] ?? "default"} label={LIFECYCLE_LABEL[d.lifecycle] ?? d.lifecycle} />
        {d.followup_at && <Typography variant="body2">Next follow-up <DateTimeText value={d.followup_at} /></Typography>}
        {d.lead_id != null && hasPerm(PERM.viewLeadSource) && <Link component={RouterLink} to={`/leads/${d.lead_id}/source-journey`}>Source journey</Link>}
      </Stack>
      {d.stage === "NOT_INTERESTED_PENDING" && <Alert severity="info">A Not Interested request is waiting for Marketing / Admin. This lead is not active pipeline. If it is rejected it returns here.</Alert>}
      {open && (
        <Stack direction="row" spacing={1}>
          {d.allowed_outcomes.includes("CONVERT") && d.lead_id != null && <Button variant="contained" color="success" onClick={() => setConverting(true)}>Convert to client</Button>}
          {d.allowed_outcomes.includes("NOT_INTERESTED") && <Button variant="outlined" color="warning" onClick={() => setNotInterested(true)}>Not Interested</Button>}
          {d.allowed_outcomes.includes("WON") && <Button variant="contained" color="success" onClick={() => setClosing("WON")}>Won</Button>}
          {d.allowed_outcomes.includes("LOST") && <Button variant="outlined" color="warning" onClick={() => setClosing("LOST")}>Lost</Button>}
        </Stack>
      )}
      {converting && d.lead_id != null && <ConvertLeadDialog leadId={d.lead_id} onClose={() => { setConverting(false); void refresh(); }} />}
      {notInterested && <NotInterestedDialog d={d} onClose={() => setNotInterested(false)} />}
      {closing && <CloseClientDialog d={d} initial={closing} onClose={() => setClosing(null)} />}
      {open && <LogCall d={d} />}
      <Typography variant="h3" component="h2">Call history</Typography>
      {!d.calls.length && <Typography variant="body2">No calls yet.</Typography>}
      {d.calls.map((c) => <Typography key={`${c.source}${c.id}`} variant="body2"><DateTimeText value={c.at} /> · {c.outcome}</Typography>)}
      <MeetingFollowup d={d} />
      <Typography variant="h3" component="h2">Product proposals</Typography>
      {!d.proposals.length && <Alert severity="info">No product proposed yet.</Alert>}
      {d.proposals.map((p) => <ProposalCard key={p.id} p={p} pipelineId={d.id} />)}
      {open && used.size < PRODUCTS.length && (
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack spacing={1}>
            <TextField select size="small" label="Propose a product" value={product} onChange={(e) => setProduct(e.target.value as PipelineProduct)}>
              {PRODUCTS.filter((x) => !used.has(x)).map((x) => <MenuItem key={x} value={x}>{x}</MenuItem>)}
            </TextField>
            <TextField size="small" label="Expected amount (₹)" value={amount} onChange={(e) => setAmount(e.target.value)} error={!!fieldErr(propose.error, "expected_amount")} helperText={fieldErr(propose.error, "expected_amount")} />
            <ApiErrorAlert error={propose.error} />
            <Box><Button size="small" variant="contained" disabled={!product || propose.isPending} onClick={() => propose.mutate()}>Add proposal</Button></Box>
          </Stack>
        </Paper>
      )}
      <ScoringPanel id={d.id} />
      <Typography variant="h3" component="h2">Timeline</Typography>
      {!d.events.length && <Typography variant="body2">Nothing recorded yet.</Typography>}
      {[...d.events].map((e, i) => <Typography key={i} variant="body2"><DateTimeText value={e.at} /> · {EVENT_LABEL[e.kind] ?? e.kind.toLowerCase().replace(/_/g, " ")}{e.note ? ` — ${e.note}` : ""}</Typography>)}
    </Stack>
  );
}
