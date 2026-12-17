import {
  Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, Tab, Tabs,
  Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link as RouterLink, useNavigate, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { clientsApi, crmApi, employeesApi } from "../../api/endpoints";
import { PERM, type ClientDetail, type MetricState } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { istToday } from "../../app/businessDate";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { ClientHoldingsPanel } from "../portfolio/ClientHoldingsPanel";
import { DateTimeText } from "../../components/DateTimeText";
import { KYC_LABEL, KYC_VERIFICATION_LABEL } from "./ClientsPage";
import { REVIEW_STATUS_LABEL } from "./PortfolioReviewDetailPage";
import { LogActivityDialog } from "../crm/CrmDialogs";
import { CreateLeadDialog } from "../leadHub/CreateLeadDialog";
import { NewOpportunityDialog } from "../crm/PipelinePage";

type AdminAction = "reassign" | "deactivate" | "reactivate";

/** Admin: reassign the client to another RM (access moves, history stays) or deactivate /
 * reactivate it. Every change needs a reason and is logged (the server re-checks the RM). */
function ClientAdminDialog({ client, action, onClose }: { client: ClientDetail; action: AdminAction; onClose: () => void }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const [search, setSearch] = useState("");
  const [rm, setRm] = useState("");
  const people = useQuery({
    queryKey: ["employees", "rm-search", search], enabled: action === "reassign",
    queryFn: () => employeesApi.list({ search, is_active: true, has_login: true, page_size: 50 }),
  });
  const save = useMutation({
    mutationFn: () => (action === "reassign" ? clientsApi.reassign(client.id, client.version, Number(rm), reason)
      : clientsApi.setActive(client.id, client.version, action === "reactivate", reason)),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["client", client.id] }); onClose(); },
    // N3: after a refusal (e.g. 409, changed meanwhile) reload, so a retry uses the fresh version.
    onError: () => qc.invalidateQueries({ queryKey: ["client", client.id] }),
  });
  const title = action === "reassign" ? "Reassign client" : action === "deactivate" ? "Deactivate client" : "Reactivate client";
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{title}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        {action === "reassign" && (<>
          <TextField label="Search employee" value={search} onChange={(e) => setSearch(e.target.value)} />
          <TextField select label="New Relationship Manager" required value={rm} onChange={(e) => setRm(e.target.value)}
            error={!!(save.error instanceof ApiError && save.error.fields?.rm)} helperText={save.error instanceof ApiError ? save.error.fields?.rm?.join(" ") : "Only an active Relationship Manager is accepted."}>
            {(people.data?.results ?? []).filter((p) => p.id !== client.assigned_rm).map((p) => <MenuItem key={p.id} value={String(p.id)}>{p.full_name} ({p.department.code})</MenuItem>)}
          </TextField>
        </>)}
        <TextField label="Reason" required value={reason} onChange={(e) => setReason(e.target.value)} />
        <ApiErrorAlert error={save.error} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!reason.trim() || (action === "reassign" && !rm) || save.isPending} onClick={() => save.mutate()}>Confirm</Button></DialogActions>
    </Dialog>
  );
}

const STATE_LABEL: Record<MetricState, string> = { KNOWN: "Known", UNKNOWN: "Unknown", NOT_APPLICABLE: "Not applicable" };
const inr = (v: string | null) => (v === null ? "—" : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <Card variant="outlined" component="section" aria-label={title}><CardContent>
    <Typography variant="overline" color="text.secondary" component="h2">{title}</Typography>{children}</CardContent></Card>;
}

/** The five OFFICIAL financial values (clients_portfolio_value). Unchanged data and unchanged table;
 * shown only as the fallback while verified holdings are not served (see ClientHoldingsPanel). */
function OfficialValuesTable({ id }: { id: number }) {
  const portfolio = useQuery({ queryKey: ["client", id, "portfolio"], queryFn: () => clientsApi.portfolio(id) });
  return (
    <Table size="small" aria-label="Portfolio values">
      <TableHead><TableRow><TableCell>Metric</TableCell><TableCell>State</TableCell><TableCell>Amount</TableCell><TableCell>As of</TableCell></TableRow></TableHead>
      <TableBody>{(portfolio.data ?? []).map((row) => (
        <TableRow key={row.metric}>
          <TableCell>{row.label}</TableCell>
          <TableCell>{row.recorded ? STATE_LABEL[row.state] : "Not recorded"}</TableCell>
          <TableCell>{inr(row.amount)}{row.entered_frequency && <Typography variant="caption" display="block">entered {inr(row.entered_amount)} {row.entered_frequency.toLowerCase()}</Typography>}</TableCell>
          <TableCell>{row.as_of_date ?? "—"}</TableCell>
        </TableRow>))}
      </TableBody>
    </Table>
  );
}

export function ClientProfilePage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const { hasPerm } = useAuth();
  const [tab, setTab] = useState(0);
  const navigate = useNavigate();
  const [logging, setLogging] = useState(false);
  const [booking, setBooking] = useState(false);
  const [opening, setOpening] = useState(false);
  const [adminAction, setAdminAction] = useState<AdminAction | null>(null);
  const [kycOpen, setKycOpen] = useState(false);
  const [kyc, setKyc] = useState({ status: "COMPLETED", completed_on: istToday(), note: "" });
  const client = useQuery({ queryKey: ["client", id], queryFn: () => clientsApi.get(id) });
  // P5 (27 Oct 2026): a department-only reader (Operations, for KYC) gets no portfolio or reviews.
  const roleReader = hasPerm(PERM.workOwnClients) || hasPerm(PERM.viewAllClients);
  const reviews = useQuery({ queryKey: ["client", id, "reviews"], queryFn: () => clientsApi.reviews(id), enabled: roleReader });
  const history = useQuery({ queryKey: ["client", id, "history"], queryFn: () => clientsApi.history(id), enabled: tab === 3 && roleReader });
  const activities = useQuery({ queryKey: ["client", id, "activities"], queryFn: () => crmApi.activities({ client: id }), enabled: tab === 2 });
  const transactions = useQuery({ queryKey: ["client", id, "transactions"], queryFn: () => crmApi.transactions({ client: id }), enabled: tab === 2 });
  const refresh = () => qc.invalidateQueries({ queryKey: ["client", id] });
  // Release B (30 Oct 2026): a review is a change proposal, edited and decided on its own page.
  const createReview = useMutation({
    mutationFn: () => clientsApi.createReview(id, istToday(), ""),
    onSuccess: async (review) => { await refresh(); navigate(`/clients/reviews/${review.id}`); },
  });
  const saveKyc = useMutation({
    mutationFn: () => clientsApi.kyc(id, client.data?.version ?? 0, kyc.status, kyc.status === "COMPLETED" ? kyc.completed_on : null, kyc.note),
    onSuccess: async () => { setKycOpen(false); await refresh(); },
    onError: () => refresh(), // N3: a retry uses the fresh version
  });
  if (client.isError) return <ApiErrorAlert error={client.error} />;
  const c = client.data;
  if (!c) return <Typography>Loading…</Typography>;
  const can = (a: string) => c.allowed_actions.includes(a);
  const openReview = (reviews.data ?? []).find((r) => ["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED"].includes(r.status));
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">{c.client_code} · {c.name}</Typography>
        <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
          {!c.is_active && <Chip color="warning" label="Deactivated" />}
          <Chip variant="outlined" label={KYC_VERIFICATION_LABEL[c.kyc_status]} />
          {c.review_due_on && (hasPerm(PERM.workOwnClients)
            ? <RouterLink to="/clients/review-schedule" style={{ textDecoration: "none" }}><Chip clickable variant="outlined" label={`Review due ${c.review_due_on}`} /></RouterLink>
            : <Chip variant="outlined" label={`Review due ${c.review_due_on}`} />)}
          {c.source_lead && <Chip variant="outlined" label={`From lead ${c.source_lead}`} />}
        </Stack>
      </Box>
      <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", gap: 1 }}>
        {hasPerm(PERM.workOwnActivities) && can("edit") && <Button variant="outlined" onClick={() => setLogging(true)}>Log activity</Button>}
        {hasPerm(PERM.workOwnActivities) && can("edit") && (
          <Button variant="outlined" onClick={() => setBooking(true)}>Submit business</Button>
        )}
        {hasPerm(PERM.workOwnActivities) && can("edit") && <Button variant="outlined" onClick={() => setOpening(true)}>New opportunity</Button>}
        {can("record_kyc") && <Button variant="outlined" onClick={() => setKycOpen(true)}>Record KYC</Button>}
        {can("reassign") && <Button variant="outlined" onClick={() => setAdminAction("reassign")}>Reassign</Button>}
        {can("deactivate") && <Button variant="outlined" color="warning" onClick={() => setAdminAction("deactivate")}>Deactivate</Button>}
        {can("reactivate") && <Button variant="outlined" onClick={() => setAdminAction("reactivate")}>Reactivate</Button>}
      </Stack>
      {/* K2 (28 Oct 2026): the server refuses business for a client whose KYC is not completed. */}
      {hasPerm(PERM.workOwnActivities) && can("edit") && c.submit_blocked_reason && (
        <Alert id="submit-blocked" severity="info">
          {c.submit_blocked_reason} You can still create the lead now: only recording the financial transaction waits for KYC.
        </Alert>
      )}
      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="Client sections">
        <Tab label="Details" /><Tab label="Portfolio & reviews" /><Tab label="Activities & business" /><Tab label="History" />
      </Tabs>
      {tab === 0 && (
        <Section title="Details">
          {([["Mobile", c.mobile], ["PAN", c.pan ?? "—"], ["E-mail", c.email || "—"], ["City", c.city || "—"],
            ["Client type", c.client_type?.label ?? "—"], ["Potential", c.potential?.label ?? "—"],
            ["KYC completed", c.kyc_completed_on ?? "—"], ["Relationship Manager", c.assigned_rm_name], ["Remarks", c.remarks || "—"]] as const)
            .map(([k, v]) => <Typography key={k} variant="body2"><strong>{k}:</strong> {v}</Typography>)}
        </Section>
      )}
      {tab === 1 && !roleReader && (
        <Alert severity="info">Portfolio values and reviews are not shown to KYC verifiers.</Alert>
      )}
      {tab === 1 && roleReader && (
        <Stack spacing={2}>
          <Section title="Portfolio">
            {/* Package 2: the verified-holdings panel replaces the official-values table WHEN the server
                serves holdings. While the baseline flag is off (404) or this role may not read holdings
                (403) the table below is shown exactly as before. The official data is never deleted. */}
            <ClientHoldingsPanel clientId={id} fallback={<OfficialValuesTable id={id} />} />
          </Section>
          <Section title="Portfolio reviews">
            <Typography variant="body2" color="text.secondary">
              Official values change only through a review: propose the change with a reason; an Admin recommends it and an
              Admin approves it.
            </Typography>
            {can("create_review") && !openReview && (
              <Button variant="outlined" size="small" sx={{ mt: 1 }} onClick={() => createReview.mutate()} disabled={createReview.isPending}>Start a review / propose changes</Button>
            )}
            <ApiErrorAlert error={createReview.error} />
            {(reviews.data ?? []).map((r) => (
              <Box key={r.id} sx={{ mt: 1 }}>
                <Typography variant="body2">
                  <RouterLink to={`/clients/reviews/${r.id}`}><strong>{r.review_date}</strong></RouterLink> — {REVIEW_STATUS_LABEL[r.status] ?? r.status}
                  {r.decision_remarks && ` (${r.decision_remarks})`}
                </Typography>
                {r.capabilities?.can_edit_draft && <Typography variant="caption" color="primary">Your draft — open it to propose changes and submit.</Typography>}
                {r.snapshot.length > 0 && <Typography variant="caption" color="text.secondary">Snapshot: {r.snapshot.map((v) => `${v.metric} ${v.state === "KNOWN" ? inr(v.amount) : v.state}`).join(" · ")}</Typography>}
              </Box>
            ))}
          </Section>
        </Stack>
      )}
      {tab === 2 && (
        <Stack spacing={2}>
          <Section title="Activities">
            {(activities.data?.results ?? []).length === 0 && <Typography variant="body2" color="text.secondary">No activities logged.</Typography>}
            {(activities.data?.results ?? []).map((a) => (
              <Typography key={a.id} variant="body2"><DateTimeText value={a.occurred_at} /> · {a.kind_name}{a.mode && ` (${a.mode})`} · {a.purpose || a.notes} {a.corrected && <Chip size="small" label="corrected" />}</Typography>
            ))}
          </Section>
          <Section title="Business transactions">
            {(transactions.data?.results ?? []).length === 0 && <Typography variant="body2" color="text.secondary">No transactions.</Typography>}
            {(transactions.data?.results ?? []).map((t) => (
              <Typography key={t.id} variant="body2">{t.transaction_date} · {t.product_category_name} · {inr(t.amount)} · {t.external_ref} · <strong>{t.status}</strong>{t.counts_for_kpi ? " (counts)" : ""}</Typography>
            ))}
          </Section>
        </Stack>
      )}
      {tab === 3 && !roleReader && <Alert severity="info">The client history is not shown to KYC verifiers.</Alert>}
      {tab === 3 && roleReader && (
        <Section title="History">
          {(history.data ?? []).map((h) => (
            <Typography key={h.id} variant="body2"><DateTimeText value={h.created_at} /> · {h.action} · {h.actor}{h.reason && ` — ${h.reason}`}</Typography>
          ))}
        </Section>
      )}
      {logging && <LogActivityDialog clientId={c.id} onClose={() => setLogging(false)} />}
      {booking && <CreateLeadDialog client={{ id: c.id, name: c.name, mobile: c.mobile, rmId: c.assigned_rm }} onClose={() => setBooking(false)} onCreated={(id) => navigate(`/business-leads/${id}`)} />}
      {opening && <NewOpportunityDialog clientId={c.id} onClose={() => setOpening(false)} />}
      {adminAction && <ClientAdminDialog client={c} action={adminAction} onClose={() => setAdminAction(null)} />}
      <Dialog open={kycOpen} onClose={() => setKycOpen(false)} fullWidth maxWidth="xs">
        <DialogTitle>Record KYC</DialogTitle>
        <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
          <TextField select label="KYC status" value={kyc.status} onChange={(e) => setKyc({ ...kyc, status: e.target.value })}>
            {Object.entries(KYC_LABEL).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
          </TextField>
          {kyc.status === "COMPLETED" && <TextField type="date" label="Completed on" value={kyc.completed_on}
            onChange={(e) => setKyc({ ...kyc, completed_on: e.target.value })} slotProps={{ inputLabel: { shrink: true } }} />}
          <TextField label="Note" value={kyc.note} onChange={(e) => setKyc({ ...kyc, note: e.target.value })} />
          <ApiErrorAlert error={saveKyc.error} />
        </Stack></DialogContent>
        <DialogActions><Button onClick={() => setKycOpen(false)}>Cancel</Button>
          <Button variant="contained" disabled={saveKyc.isPending} onClick={() => saveKyc.mutate()}>Save</Button></DialogActions>
      </Dialog>
      {!c.is_active && <Alert severity="info">This client is deactivated: details are read-only.</Alert>}
    </Stack>
  );
}
