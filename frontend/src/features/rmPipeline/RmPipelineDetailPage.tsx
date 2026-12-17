import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { pipelineApi } from "../../api/endpoints";
import { useAuth } from "../../app/AuthProvider";
import { PERM, type PipelineDetail, type PipelineProduct, type PipelineProposal } from "../../api/types";
import { formatBusinessDate } from "../../components/DateTimeText";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { ConvertLeadDialog } from "../clients/ConvertLeadDialog";

const PRODUCTS: PipelineProduct[] = ["SIP", "LUMPSUM", "INSURANCE", "LOAN"];
const RESPONSE_LABEL: Record<PipelineProposal["response"], string> = { PENDING: "Pending", INTERESTED: "Interested", CALLBACK: "Call back", NOT_INTERESTED: "Not interested" };
const LEAD_OUTCOMES = [["CONNECTED_INTERESTED", "Connected - interested"], ["CONNECTED_NOT_INTERESTED", "Connected - not interested"], ["NO_ANSWER", "No answer"], ["BUSY_CALL_BACK", "Busy / call back"], ["WRONG_NUMBER", "Wrong number"], ["SWITCHED_OFF", "Switched off"]] as const;
const LIFECYCLE_LABEL: Record<string, string> = { ACTIVE: "Active", NOT_INTERESTED_PENDING: "Pending closure", NOT_INTERESTED: "Not interested", CONVERTED: "Converted to client", WON: "Won", LOST: "Lost" };
const LIFECYCLE_COLOR: Record<string, "success" | "warning" | "default" | "info"> = { ACTIVE: "info", NOT_INTERESTED_PENDING: "warning", NOT_INTERESTED: "default", CONVERTED: "success", WON: "success", LOST: "default" };
const EVENT_LABEL: Record<string, string> = { GOAL_PLANNING: "Goal planning", INTERESTED: "Marked Interested", PROPOSED: "Product proposed", FOLLOWUP: "Follow-up set", CALL: "Call logged", CLOSURE_REQUESTED: "Not Interested requested", CLOSURE_REJECTED: "Not Interested rejected", NOT_INTERESTED: "Not interested", CONVERTED: "Converted to client" };
const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

function useRefresh(id: number) {
  const qc = useQueryClient();
  return async () => {
    await qc.invalidateQueries({ queryKey: ["rm-pipeline-detail", id] }); await qc.invalidateQueries({ queryKey: ["rm-pipeline"] });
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

function GoalForm({ d }: { d: PipelineDetail }) {
  const refresh = useRefresh(d.id);
  const empty = { goal_name: "", purpose: "", target_amount: "", target_date: "", horizon_years: "", preferences: "", note: "" };
  const [f, setF] = useState(empty);
  const set = (k: keyof typeof empty) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const goal = useMutation({
    mutationFn: () => pipelineApi.goalPlanning(d.id, { ...f, target_date: f.target_date || null }),
    onSuccess: async () => { setF(empty); await refresh(); },
  });
  const err = (k: string) => ({ error: !!fieldErr(goal.error, k), helperText: fieldErr(goal.error, k) });
  return (
    <Paper variant="outlined" sx={{ p: 2 }} aria-label="Finance goal">
      <Stack spacing={1.5}>
        <Typography variant="h3" component="h3">Finance goal</Typography>
        <Typography variant="body2" color="text.secondary">Goal Planning is an activity. It is not a product and never counts as revenue.</Typography>
        {d.goal_planning.map((g, i) => (
          <Typography key={i} variant="body2">
            <DateTimeText value={g.at} /> {[g.goal_name, g.purpose, g.target_amount ? `target ₹${Number(g.target_amount).toLocaleString("en-IN")}` : "", g.target_date ? `by ${formatBusinessDate(g.target_date)}` : "", g.horizon_years ? `${g.horizon_years} yr horizon` : "", g.preferences ? `preferences: ${g.preferences}` : "", g.note].filter(Boolean).join(" · ")}
          </Typography>
        ))}
        <Box sx={{ display: "grid", gap: 1.5, gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" } }}>
          <TextField size="small" label="Goal name" value={f.goal_name} onChange={set("goal_name")} {...err("goal_name")} />
          <TextField size="small" label="Purpose" value={f.purpose} onChange={set("purpose")} {...err("purpose")} />
          <TextField size="small" label="Target amount (₹)" value={f.target_amount} onChange={set("target_amount")} slotProps={{ htmlInput: { inputMode: "decimal" } }} {...err("target_amount")} />
          <TextField size="small" type="date" label="Target date" value={f.target_date} onChange={set("target_date")} slotProps={{ inputLabel: { shrink: true } }} {...err("target_date")} />
          <TextField size="small" label="Horizon (years)" value={f.horizon_years} onChange={set("horizon_years")} slotProps={{ htmlInput: { inputMode: "decimal" } }} {...err("horizon_years")} />
          <TextField size="small" label="Preferences" value={f.preferences} onChange={set("preferences")} {...err("preferences")} />
        </Box>
        <TextField size="small" multiline label="Goal planning note" value={f.note} onChange={set("note")} />
        <ApiErrorAlert error={goal.error} />
        <Box><Button size="small" variant="outlined" disabled={goal.isPending || !Object.values(f).some((v) => v.trim())} onClick={() => goal.mutate()}>Record Goal Planning</Button></Box>
      </Stack>
    </Paper>
  );
}

/** One pipeline parent: Goal Planning (an activity), one proposal per product, outcomes and calls. */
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
      {open && <GoalForm d={d} />}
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
      {open && <LogCall d={d} />}
      <Typography variant="h3" component="h2">Call history</Typography>
      {!d.calls.length && <Typography variant="body2">No calls yet.</Typography>}
      {d.calls.map((c) => <Typography key={`${c.source}${c.id}`} variant="body2"><DateTimeText value={c.at} /> · {c.outcome}</Typography>)}
      <Typography variant="h3" component="h2">Timeline</Typography>
      {!d.events.length && <Typography variant="body2">Nothing recorded yet.</Typography>}
      {[...d.events].map((e, i) => <Typography key={i} variant="body2"><DateTimeText value={e.at} /> · {EVENT_LABEL[e.kind] ?? e.kind.toLowerCase().replace(/_/g, " ")}{e.note ? ` — ${e.note}` : ""}</Typography>)}
    </Stack>
  );
}
