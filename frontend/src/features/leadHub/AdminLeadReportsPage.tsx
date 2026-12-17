/** Admin / manager views: SLA overdue report, contribution report, Loan pipeline / day-end / RM flags. */
import { Alert, Button, FormControlLabel, Paper, Stack, Switch, Tab, Table, TableBody, TableCell, TableHead, TableRow, Tabs, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { sourcingApi } from "../sourcing/sourcingApi";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { fmtRemaining, inr, leadHubApi, type LoanDayEnd, type LoanPipeline, type LoanRmFlags } from "./leadHubApi";

export function AdminLeadReportsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const [tab, setTab] = useState("overdue");
  return (
    <Stack spacing={2}>
      {!embedded && <Typography variant="h2" component="h1">Lead reports</Typography>}
      <Tabs value={tab} onChange={(_, v: string) => setTab(v)} aria-label="Lead reports" variant="scrollable">
        <Tab value="overdue" label="Overdue stages" /><Tab value="contribution" label="Contribution" />
        <Tab value="targets" label="Target setup" /><Tab value="pipeline" label="Loan pipeline" /><Tab value="day_end" label="Loan day-end control" /><Tab value="rm_flags" label="RM weekly flags" />
      </Tabs>
      {tab === "overdue" && <OverdueTab />}
      {tab === "contribution" && <ContributionTab />}
      {tab === "targets" && <TargetsTab />}
      {(tab === "pipeline" || tab === "day_end" || tab === "rm_flags") && <LoanTab view={tab} />}
    </Stack>
  );
}

const REVIEW_LABEL: Record<string, string> = {
  NO_REASON: "No reason yet", PENDING_REVIEW: "Pending review", ACCEPTED: "Accepted",
  REJECTED: "Rejected", CLARIFICATION_REQUIRED: "Clarification required",
};

/** Admin Overdue Cases Review: an explanation is accountability only. Accepting or rejecting it never moves the
 * original deadline, never erases the overdue event and never changes a score. */
function OverdueTab() {
  const qc = useQueryClient();
  const [missing, setMissing] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const [comment, setComment] = useState("");
  const q = useQuery({ queryKey: ["leadhub", "overdue", missing], queryFn: () => leadHubApi.overdue(missing) });
  const detail = useQuery({ queryKey: ["leadhub", "overdue-case", open], queryFn: () => leadHubApi.overdueCase(open as number), enabled: open !== null });
  const review = useMutation({
    mutationFn: (decision: "ACCEPT" | "REJECT" | "REQUEST_CLARIFICATION") => leadHubApi.reviewOverdue(open as number, decision, comment),
    onSuccess: () => { setComment(""); void qc.invalidateQueries({ queryKey: ["leadhub"] }); },
  });
  const c = detail.data;
  const decided = c?.review_status === "ACCEPTED";
  const waiting = c?.review_status === "REJECTED" || c?.review_status === "CLARIFICATION_REQUIRED";
  return (
    <Paper sx={{ p: 2, overflowX: "auto" }}>
      <FormControlLabel control={<Switch checked={missing} onChange={(e) => setMissing(e.target.checked)} />} label="Only stages with no reason yet" />
      <ApiErrorAlert error={q.error} />
      <Table size="small" aria-label="Overdue stages"><TableHead><TableRow><TableCell>Lead</TableCell><TableCell>Stage</TableCell><TableCell>Responsible</TableCell><TableCell>Original deadline</TableCell><TableCell>Late by</TableCell><TableCell>Reason</TableCell><TableCell>Review</TableCell><TableCell /></TableRow></TableHead>
        <TableBody>
          {(q.data?.results ?? []).map((r) => (
            <TableRow key={r.id}><TableCell><RouterLink to={`/business-leads/${r.lead_id}`}>{r.lead_no}</RouterLink> {r.lead_name}</TableCell><TableCell>{r.label}</TableCell>
              <TableCell>{r.responsible?.full_name ?? "—"}</TableCell><TableCell><DateTimeText value={r.due_at} /></TableCell><TableCell>{fmtRemaining(r.overdue_seconds)}</TableCell><TableCell>{r.reason?.text ?? "Not given"}</TableCell>
              <TableCell>{REVIEW_LABEL[r.review_status] ?? r.review_status}</TableCell>
              <TableCell>{r.reason && <Button size="small" onClick={() => { setOpen(r.id); setComment(""); }}>Review</Button>}</TableCell></TableRow>
          ))}
          {q.data && q.data.results.length === 0 && <TableRow><TableCell colSpan={8}>No missed stages.</TableCell></TableRow>}
        </TableBody></Table>
      {open !== null && c && (
        <Paper variant="outlined" sx={{ p: 2, mt: 2 }} aria-label="Overdue case review">
          <Stack spacing={1}>
            <Typography variant="h3" component="h2">{c.lead_no} · {c.lead_name} · {c.label}</Typography>
            <Typography variant="body2">Employee: {c.assigned_employee ?? "—"} · Source: {c.source} · Department: {c.department || "—"}</Typography>
            <Typography variant="body2">Original deadline <DateTimeText value={c.due_at} /> (never moved) · Completed: {c.completed_at ? <DateTimeText value={c.completed_at} /> : "not yet"}</Typography>
            <Typography variant="body2">Explanation: {c.reason?.text ?? "—"}</Typography>
            <Typography variant="body2">Review status: <strong>{REVIEW_LABEL[c.review_status] ?? c.review_status}</strong>{c.reviewed_by ? ` by ${c.reviewed_by}` : ""}</Typography>
            <Table size="small" aria-label="Review trail"><TableBody>
              {c.trail.map((t, i) => <TableRow key={i}><TableCell>{t.kind.replace("_", " ")}</TableCell><TableCell>{t.by}</TableCell><TableCell>{t.comment}</TableCell><TableCell><DateTimeText value={t.at} /></TableCell></TableRow>)}
            </TableBody></Table>
            {!decided && !waiting && (
              <>
                <TextField size="small" multiline minRows={2} label="Admin comment (required to reject or ask for clarification)" value={comment} onChange={(e) => setComment(e.target.value)} />
                <ApiErrorAlert error={review.error} />
                <Stack direction="row" spacing={1}>
                  <Button size="small" variant="contained" disabled={review.isPending} onClick={() => review.mutate("ACCEPT")}>Accept</Button>
                  <Button size="small" color="warning" disabled={review.isPending || comment.trim().length < 3} onClick={() => review.mutate("REQUEST_CLARIFICATION")}>Request clarification</Button>
                  <Button size="small" color="error" disabled={review.isPending || comment.trim().length < 3} onClick={() => review.mutate("REJECT")}>Reject</Button>
                </Stack>
              </>
            )}
            {waiting && <Alert severity="info">Waiting for the employee&apos;s response.</Alert>}
            <Button size="small" onClick={() => setOpen(null)} sx={{ alignSelf: "flex-start" }}>Close</Button>
          </Stack>
        </Paper>
      )}
    </Paper>
  );
}

export function ContributionTab() {
  const q = useQuery({ queryKey: ["leadhub", "contribution"], queryFn: () => leadHubApi.contribution() });
  const d = q.data;
  return (
    <Stack spacing={2}>
      <ApiErrorAlert error={q.error} />
      {d && <Alert severity="info">{d.quarter_label}. {d.note}</Alert>}
      {d && (
        <>
          <Paper sx={{ p: 2, overflowX: "auto" }}>
            <Typography variant="h3" component="h2">Target progress (common targets)</Typography>
            <Table size="small" aria-label="Product targets"><TableHead><TableRow><TableCell>Product</TableCell><TableCell>Target</TableCell><TableCell>Achieved</TableCell><TableCell>% </TableCell><TableCell>Pending</TableCell><TableCell>Failed</TableCell></TableRow></TableHead>
              <TableBody>{d.products.map((p) => (
                <TableRow key={p.product}><TableCell>{p.code} · {p.product}</TableCell>
                  <TableCell>{p.target == null ? "Not set" : p.unit === "count" ? `${p.target} cases` : inr(p.target)}</TableCell>
                  <TableCell>{p.unit === "count" ? `${p.converted} cases` : inr(p.achieved)}</TableCell><TableCell>{p.pct ?? "—"}</TableCell>
                  <TableCell>{p.pending_count}</TableCell><TableCell>{p.failed}</TableCell></TableRow>))}</TableBody></Table>
          </Paper>
          <Paper sx={{ p: 2, overflowX: "auto" }}>
            <Typography variant="h3" component="h2">Source credit by employee</Typography>
            <Table size="small" aria-label="Source credit"><TableBody>
              {d.employees.map((e) => <TableRow key={e.employee.id}><TableCell>{e.employee.full_name}</TableCell><TableCell>{Object.entries(e.by_product).map(([p, c]) => `${p}: ${inr(c.amount)} (${c.converted})`).join(" · ")}</TableCell></TableRow>)}
              {d.employees.length === 0 && <TableRow><TableCell>No credited business this quarter.</TableCell></TableRow>}
            </TableBody></Table>
          </Paper>
          <Paper sx={{ p: 2, overflowX: "auto" }}>
            <Typography variant="h3" component="h2">Work done by role (counts, not business credit)</Typography>
            <Table size="small" aria-label="Work credits"><TableHead><TableRow><TableCell>Employee</TableCell><TableCell>Role</TableCell><TableCell>Done</TableCell><TableCell>On time</TableCell><TableCell>Late</TableCell></TableRow></TableHead>
              <TableBody>{(d.work_credits ?? []).map((w, i) => <TableRow key={i}><TableCell>{w.employee.full_name}</TableCell><TableCell>{w.role}</TableCell><TableCell>{w.done}</TableCell><TableCell>{w.on_time}</TableCell><TableCell>{w.late}</TableCell></TableRow>)}</TableBody></Table>
          </Paper>
        </>
      )}
    </Stack>
  );
}

function LoanTab({ view }: { view: "pipeline" | "day_end" | "rm_flags" }) {
  const q = useQuery({ queryKey: ["leadhub", "loan", view], queryFn: () => leadHubApi.loanPipeline(view) });
  const d = q.data;
  return (
    <Paper sx={{ p: 2, overflowX: "auto" }}>
      <ApiErrorAlert error={q.error} />
      {d && view === "pipeline" && Object.entries((d as LoanPipeline).buckets).map(([bucket, cases]) => (
        <div key={bucket}>
          <Typography variant="subtitle2" sx={{ mt: 1 }}>{bucket.replaceAll("_", " ")} ({(d as LoanPipeline).counts[bucket] ?? cases.length})</Typography>
          <Table size="small" aria-label={`Bucket ${bucket}`}><TableBody>
            {cases.map((c) => <TableRow key={c.id}><TableCell><RouterLink to={`/business-leads/${c.id}`}>{c.lead_no}</RouterLink> {c.name}</TableCell><TableCell>{c.stage_label}</TableCell><TableCell>{c.loan_manager?.full_name ?? "—"}</TableCell><TableCell>RM: {c.referring_rm?.full_name ?? "—"}</TableCell><TableCell>{c.outstanding} docs outstanding</TableCell></TableRow>)}
          </TableBody></Table>
        </div>
      ))}
      {d && view === "day_end" && (
        <>
          <Typography variant="body2">Open Loan files at day end ({(d as LoanDayEnd).count}). Review refs: {(d as LoanDayEnd).refs.join(", ")}</Typography>
          <Table size="small" aria-label="Day end"><TableBody>{(d as LoanDayEnd).cases.map((c) => <TableRow key={c.id}><TableCell><RouterLink to={`/business-leads/${c.id}`}>{c.lead_no}</RouterLink> {c.name}</TableCell><TableCell>{c.stage_label}</TableCell><TableCell>{c.loan_manager?.full_name ?? "—"}</TableCell><TableCell>{c.overdue_stages.map((o) => o.label).join(", ") || "—"}</TableCell></TableRow>)}</TableBody></Table>
        </>
      )}
      {d && view === "rm_flags" && (
        <Table size="small" aria-label="RM flags"><TableHead><TableRow><TableCell>Lead</TableCell><TableCell>RM</TableCell><TableCell>State</TableCell><TableCell>Due</TableCell></TableRow></TableHead>
          <TableBody>{(d as LoanRmFlags).flags.map((f) => <TableRow key={f.prospect}><TableCell><RouterLink to={`/business-leads/${f.prospect}`}>{f.lead_no}</RouterLink> {f.name}</TableCell><TableCell>{f.rm.full_name}</TableCell><TableCell>{f.state}</TableCell><TableCell><DateTimeText value={f.due_at} /></TableCell></TableRow>)}
            {(d as LoanRmFlags).flags.length === 0 && <TableRow><TableCell colSpan={4}>No late RM document collections.</TableCell></TableRow>}</TableBody></Table>
      )}
    </Paper>
  );
}

/** Admin sets the common quarterly targets (I15 Insurance, I16 SIP, I17 Loan, I18 Lumpsum). Each save adds a
 * NEW version; earlier versions are kept. The server refuses non-Admins and finalised quarters. */
function TargetsTab() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["leadhub", "targets"], queryFn: () => sourcingApi.targets() });
  const [f, setF] = useState({ code: "I15", effective_from: "", target_value: "", min_average_ticket: "", reason: "" });
  const m = useMutation({
    mutationFn: () => sourcingApi.setTarget({ code: f.code, effective_from: f.effective_from, target_value: f.target_value,
      min_average_ticket: f.code === "I17" && f.min_average_ticket ? f.min_average_ticket : null, reason: f.reason }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["leadhub"] }); void qc.invalidateQueries({ queryKey: ["sourcing"] }); },
  });
  const set = (k: keyof typeof f, v: string) => setF((p) => ({ ...p, [k]: v }));
  return (
    <Paper sx={{ p: 2 }}>
      <Alert severity="info" sx={{ mb: 1 }}>One target engine for every product. Source credit, RM, Insurance, Loan and Operations credit are tracked separately and are never added together.</Alert>
      <ApiErrorAlert error={q.error} />
      <Table size="small" aria-label="Current targets"><TableHead><TableRow><TableCell>Code</TableCell><TableCell>Effective from</TableCell><TableCell>Version</TableCell><TableCell>Target</TableCell><TableCell>Min average ticket</TableCell></TableRow></TableHead>
        <TableBody>{(q.data ?? []).map((t) => <TableRow key={t.id}><TableCell>{t.code}</TableCell><TableCell>{t.effective_from}</TableCell><TableCell>v{t.version}</TableCell><TableCell>{t.code === "I17" ? `${t.target_value} cases` : inr(t.target_value)}</TableCell><TableCell>{inr(t.min_average_ticket)}</TableCell></TableRow>)}</TableBody></Table>
      <Stack component="form" spacing={1} sx={{ mt: 2, maxWidth: 420 }} aria-label="Set target" onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>
        <Typography variant="subtitle2">Add a new target version</Typography>
        <TextField select size="small" label="Target code" value={f.code} onChange={(e) => set("code", e.target.value)} slotProps={{ select: { native: true } }}>
          {["I15", "I16", "I17", "I18"].map((c) => <option key={c} value={c}>{c}</option>)}
        </TextField>
        <TextField size="small" type="date" label="Quarter start" required value={f.effective_from} slotProps={{ inputLabel: { shrink: true } }} onChange={(e) => set("effective_from", e.target.value)} />
        <TextField size="small" type="number" label={f.code === "I17" ? "Target (number of disbursals)" : "Target amount (₹)"} required value={f.target_value} onChange={(e) => set("target_value", e.target.value)} />
        {f.code === "I17" && <TextField size="small" type="number" label="Minimum average ticket (₹)" value={f.min_average_ticket} onChange={(e) => set("min_average_ticket", e.target.value)} />}
        <TextField size="small" label="Reason" value={f.reason} onChange={(e) => set("reason", e.target.value)} />
        <ApiErrorAlert error={m.error} />
        <Button type="submit" variant="contained" size="small" disabled={m.isPending} sx={{ alignSelf: "flex-start" }}>Save new version</Button>
      </Stack>
    </Paper>
  );
}
