/** BUSINESS LEADS: the one place a business opportunity is created, worked, tracked, converted and credited.
 * Sent by me = leads I sourced; Received = leads I must work; All = Admin. The server scopes every list.
 * The marketing Leads / My leads pages are a different (enquiry) workflow and are not touched. */
import {
  Alert, Button, Chip, MenuItem, Paper, Stack, Tab, Table, TableBody, TableCell, TableHead, TablePagination, TableRow, Tabs, TextField, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useLocation, useNavigate, useSearchParams } from "react-router-dom";

import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useUnreadLeads } from "../leadInbox/leadInbox";
import { UnreadBadge, UnreadMark } from "../leadInbox/UnreadBadge";
import { AdminLeadReportsPage, ContributionTab } from "./AdminLeadReportsPage";
import { CentralFollowUpsPanel } from "./CentralFollowUpsPanel";
import { CreateLeadDialog } from "./CreateLeadDialog";
import { SlaClockChip } from "./SlaClockChip";
import { inr, leadHubApi, type LeadRow, type LeadView } from "./leadHubApi";
import { returnStateFrom } from "./returnTo";

const PAGE_SIZE = 25; // the server's default page size
type Tab = LeadView | "contribution" | "reports";
const PRODUCTS = ["INSURANCE", "LOAN", "SIP", "LUMPSUM"];
const STATUSES = ["SUBMITTED", "ASSIGNED", "IN_PROGRESS", "COMPLETED", "NOT_INTERESTED", "FAILED", "CANCELLED"];

function business(r: LeadRow) {
  if (r.converted) return <Chip size="small" color="success" label={`Converted ${inr(r.actual_amount)}`} />;
  if (r.payment_status) return <Chip size="small" variant="outlined" label={`Payment: ${r.payment_status.replaceAll("_", " ").toLowerCase()}`} />;
  return <>{r.expected_value ? `Expected ${inr(r.expected_value)}` : "—"}</>;
}

/** `embedded`: shown inside the RM Workspace (no page title; the sub-tab and filters live in the URL so a detail page returns to them). */
export function BusinessLeadsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { user } = useAuth();
  // 19 Dec 2026: Admin accounts keep "CFS Pipeline"; employee accounts see "Leads" (label only: routes, APIs and tables are unchanged).
  const pageTitle = user?.roles?.includes("Admin") ? "CFS Pipeline" : "Leads";
  const navigate = useNavigate();
  const location = useLocation();
  // Opened from the RM Workspace: remember the exact workspace URL (tab, sub-tab, filters) so Back restores it.
  const openState = embedded ? returnStateFrom(location) : undefined;
  const [params, setParams] = useSearchParams();
  const keep = (changes: Record<string, string>) => { if (embedded) setParams((p) => { const n = new URLSearchParams(p); for (const [k, v] of Object.entries(changes)) { if (v) n.set(k, v); else n.delete(k); } return n; }, { replace: true }); };
  const isAdmin = Boolean(user?.roles?.includes("Admin"));
  const canReports = isAdmin || Boolean(user?.roles?.includes("Boss"));
  const start = params.get("view");
  const [tab, setTab] = useState<Tab>(start === "sent" || start === "all" || start === "contribution" || start === "reports" ? (start as Tab) : "received");
  const [product, setProduct] = useState(params.get("product") ?? "");
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [stage, setStage] = useState(params.get("stage") ?? "");
  const [creating, setCreating] = useState(false);
  const [rmFilter, setRmFilter] = useState(params.get("assigned_rm") ?? "");
  // Zero-based. Kept in the URL when embedded, so Back from a lead returns to the same page.
  const [page, setPage] = useState(Math.max(0, (Number(params.get("page")) || 1) - 1));
  const goToPage = (next: number) => { setPage(next); keep({ page: next > 0 ? String(next + 1) : "" }); };
  // A different view or filter starts again from the first page.
  const change = (key: string, value: string) => { setPage(0); keep({ [key]: value, page: "" }); };
  const unread = useUnreadLeads();
  const unreadIds = new Set(unread.business_ids);
  const isList = tab === "sent" || tab === "received" || tab === "all";
  const query: Record<string, string> = {};
  if (product) query.product = product;
  if (status) query.status = status;
  if (stage.trim()) query.stage = stage.trim().toUpperCase();
  if (rmFilter) query.assigned_rm = rmFilter;
  if (page > 0) query.page = String(page + 1);
  const rmChoices = useQuery({ queryKey: ["leadhub", "rm-options"], queryFn: leadHubApi.rmOptions, staleTime: 60_000, enabled: isList });
  const q = useQuery({
    queryKey: ["leadhub", "list", tab, product, status, stage, rmFilter, page], queryFn: () => leadHubApi.list(tab as LeadView, query),
    refetchInterval: 60000, enabled: isList,
  });
  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={2} sx={{ alignItems: "center", justifyContent: "space-between", flexWrap: "wrap" }}>
        {embedded ? <Typography variant="h3" component="h2">{pageTitle}</Typography> : <Typography variant="h2" component="h1">{pageTitle}</Typography>}
        <Button variant="contained" onClick={() => setCreating(true)}>Create new lead</Button>
      </Stack>
      <Alert severity="info">
        One lead per business opportunity, from the first call to payment and credit. The source never changes; the RM, the processing
        team, quotations, payments and transactions are all on the lead.
      </Alert>
      {/* Dec 2026: Loan and Operations follow-ups. The API returns nothing (enabled: false) for any other department. */}
      {!embedded && <CentralFollowUpsPanel />}
      <Tabs value={tab} onChange={(_, v: Tab) => { setTab(v); change("view", v); }} aria-label={`${pageTitle} views`} variant="scrollable">
        <Tab value="sent" label="Sent by me" />
        <Tab value="received" label="Received" />
        {isAdmin && <Tab value="all" label={<span>All pipeline<UnreadBadge count={unread.business} /></span>} />}
        <Tab value="contribution" label="My business contribution" />
        {canReports && <Tab value="reports" label="Reports and targets" />}
      </Tabs>
      {isList && (
        <>
          <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", gap: 1 }}>
            <TextField select size="small" label="Product" value={product} sx={{ minWidth: 150 }} onChange={(e) => { setProduct(e.target.value); change("product", e.target.value); }}>
              <MenuItem value="">All</MenuItem>
              {PRODUCTS.map((p) => <MenuItem key={p} value={p}>{p}</MenuItem>)}
            </TextField>
            <TextField select size="small" label="Status" value={status} sx={{ minWidth: 170 }} onChange={(e) => { setStatus(e.target.value); change("status", e.target.value); }}>
              <MenuItem value="">All</MenuItem>
              {STATUSES.map((s) => <MenuItem key={s} value={s}>{s.replace("_", " ")}</MenuItem>)}
            </TextField>
            <TextField size="small" label="Stage code" value={stage} sx={{ minWidth: 170 }} onChange={(e) => { setStage(e.target.value); change("stage", e.target.value.trim()); }} />
            <TextField select size="small" label="Relationship Manager" value={rmFilter} sx={{ minWidth: 200 }} onChange={(e) => { setRmFilter(e.target.value); change("assigned_rm", e.target.value); }}>
              <MenuItem value="">All RMs</MenuItem>
              {(rmChoices.data ?? []).map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.full_name}</MenuItem>)}
            </TextField>
          </Stack>
          <ApiErrorAlert error={q.error} />
          <Paper sx={{ overflowX: "auto" }}>
            <Table size="small" aria-label={pageTitle}>
              <TableHead><TableRow>
                <TableCell>Lead</TableCell><TableCell>Product</TableCell><TableCell>Stage</TableCell><TableCell>Source</TableCell>
                <TableCell>RM</TableCell><TableCell>Processor</TableCell><TableCell>Payment and business</TableCell><TableCell>Clock</TableCell><TableCell />
              </TableRow></TableHead>
              <TableBody>
                {(q.data?.results ?? []).map((r) => (
                  <TableRow key={r.id} hover>
                    <TableCell>{unreadIds.has(r.id) && <UnreadMark />}{r.lead_no}{r.parent_lead_no ? ` (request of ${r.parent_lead_no})` : ""}<br />{r.name}</TableCell>
                    <TableCell>{r.product}</TableCell>
                    <TableCell>{r.stage_label}</TableCell>
                    <TableCell>{r.source_employee?.full_name ?? `Admin${r.created_by_name ? `: ${r.created_by_name}` : ""} (no sourcing credit)`}</TableCell>
                    <TableCell>{r.assigned_rm?.full_name ?? "—"}</TableCell>
                    <TableCell>{r.processing_employee?.full_name ?? "—"}</TableCell>
                    <TableCell>{business(r)}</TableCell>
                    <TableCell>{r.current_clock ? <SlaClockChip sla={r.current_clock} /> : "—"}</TableCell>
                    <TableCell><Button size="small" component={RouterLink} to={`/business-leads/${r.id}`} state={openState}>Open</Button></TableCell>
                  </TableRow>
                ))}
                {q.data && q.data.results.length === 0 && <TableRow><TableCell colSpan={9}>No {pageTitle} entries in this view.</TableCell></TableRow>}
              </TableBody>
            </Table>
            {((q.data?.count ?? 0) > PAGE_SIZE || page > 0) && (
              <TablePagination component="div" count={q.data?.count ?? -1} page={page} onPageChange={(_, next) => goToPage(next)}
                rowsPerPage={PAGE_SIZE} rowsPerPageOptions={[PAGE_SIZE]} />
            )}
          </Paper>
        </>
      )}
      {tab === "contribution" && <Paper sx={{ p: 2 }}><ContributionTab /></Paper>}
      {tab === "reports" && canReports && <AdminLeadReportsPage embedded />}
      {creating && <CreateLeadDialog onClose={() => setCreating(false)} onCreated={(id) => navigate(`/business-leads/${id}`, { state: openState })} />}
    </Stack>
  );
}
