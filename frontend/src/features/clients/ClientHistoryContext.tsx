import {
  Alert, Box, Chip, Skeleton, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography,
} from "@mui/material";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { clientsApi, crmApi } from "../../api/endpoints";
import { PERM, type PortfolioChangeRow } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText, formatBusinessDate } from "../../components/DateTimeText";
import { formatValue } from "../crm/rmDaily";
import { REVIEW_STATUS_LABEL } from "./PortfolioReviewDetailPage";

export const CONTEXT_BANNER =
  "Read-only context. It is shown for reference and cannot change this review, the approved values or any score. " +
  "The current approved values and the proposed changes are shown above; this section shows history.";

const METRIC_LABEL: Record<string, string> = {
  AUM: "AUM", SIP: "SIP (per month)", INSURANCE_PREMIUM: "Insurance premium (per year)",
  LOAN_SANCTIONED: "Loan sanctioned", LOAN_OUTSTANDING: "Loan outstanding",
};
const STATE_LABEL: Record<string, string> = { UNKNOWN: "Unknown", NOT_APPLICABLE: "Not applicable", "": "Not recorded" };
const inr = (v: string | null) => formatValue(v, "INR");

function value(state: string, amount: string | null, frequency = "", entered: string | null = null): string {
  if (state !== "KNOWN") return STATE_LABEL[state] ?? state;
  return `${inr(amount)}${frequency ? ` (entered ${inr(entered)} ${frequency.replace("_", "-").toLowerCase()})` : ""}`;
}

/** One independent section: its own loading, 403, error and empty state. */
function ContextSection<T>({ title, query, empty, isEmpty, note, children }: {
  title: string; query: UseQueryResult<T>; empty: string; isEmpty: (data: T) => boolean; note?: string; children: (data: T) => ReactNode;
}) {
  const denied = query.error instanceof ApiError && query.error.status === 403;
  return (
    <Box component="section" aria-label={title}>
      <Typography variant="subtitle1" component="h3">{title}</Typography>
      {note && <Typography variant="caption" color="text.secondary" component="div">{note}</Typography>}
      {query.isLoading && <Skeleton variant="rounded" height={64} aria-label={`Loading ${title}`} />}
      {denied && <Alert severity="info">This information is not available to your role.</Alert>}
      {query.isError && !denied && <ApiErrorAlert error={query.error} />}
      {query.data !== undefined && (isEmpty(query.data) ? <Alert severity="info" icon={false}>{empty}</Alert> : children(query.data))}
    </Box>
  );
}

/** Phase 4 (31 Oct 2026): history around the review - approved value changes, past reviews, recent
 * activity and open opportunities. Every request is a GET on an existing, scoped API; nothing is
 * inferred and nothing here changes the review. Activities and opportunities are shown only for the
 * RM they are credited to (an RM sees their own); a reassigned client's earlier ones are not widened. */
/** `lumpsum` is set only by the Summary workflow screen; Portfolio Changes and every other screen keep "AUM". */
export function ClientHistoryContext({ clientId, currentReviewId, lumpsum = false }: { clientId: number; currentReviewId: number; lumpsum?: boolean }) {
  const { hasPerm } = useAuth();
  const sees = hasPerm(PERM.viewAllActivities);
  const changes = useQuery({ queryKey: ["ctx-changes", clientId], queryFn: () => clientsApi.portfolioChanges(clientId, 50), retry: false });
  const reviews = useQuery({
    queryKey: ["ctx-reviews", clientId],
    queryFn: async () => (await clientsApi.reviewHistory(clientId, 11)).filter((r) => r.id !== currentReviewId).slice(0, 10),
    retry: false,
  });
  const activities = useQuery({ queryKey: ["ctx-activities", clientId], queryFn: () => crmApi.activityContext({ client: clientId, page_size: 10 }), retry: false });
  const opportunities = useQuery({ queryKey: ["ctx-opps", clientId], queryFn: () => crmApi.opportunities({ client: clientId, stage: "OPEN", page_size: 10 }), retry: false });
  const scope = sees ? undefined : "Shows only what is credited to you.";
  return (
    <Box component="section" aria-label="Client history context" sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="h3" component="h2">Client history</Typography>
        <Alert severity="info" icon={false}>{CONTEXT_BANNER}</Alert>

        <ContextSection title="Approved value history" query={changes} isEmpty={(d) => d.length === 0}
          empty="No approved value changes are recorded for this client yet." note="The latest 50 approved changes, newest first.">
          {(rows: PortfolioChangeRow[]) => (
            <Table size="small" aria-label="Approved value history">
              <TableHead><TableRow>
                <TableCell>Value</TableCell><TableCell>As of</TableCell><TableCell>Change</TableCell><TableCell>Approved on</TableCell>
                <TableCell>Reason</TableCell><TableCell>By</TableCell>
              </TableRow></TableHead>
              <TableBody>{rows.map((c) => (
                <TableRow key={c.id}>
                  <TableCell>{c.metric === "AUM" && lumpsum ? "Lumpsum" : METRIC_LABEL[c.metric] ?? c.metric}</TableCell>
                  <TableCell>{formatBusinessDate(c.new_as_of_date)}</TableCell>
                  <TableCell>
                    {value(c.old_state, c.old_amount)} → {value(c.new_state, c.new_amount, c.new_source_frequency, c.new_source_amount)}
                  </TableCell>
                  <TableCell><DateTimeText value={c.created_at} /></TableCell>
                  <TableCell>{c.reason}</TableCell><TableCell>{c.actor}</TableCell>
                </TableRow>
              ))}</TableBody>
            </Table>
          )}
        </ContextSection>

        <ContextSection title="Previous reviews" query={reviews} isEmpty={(d) => d.length === 0}
          empty="No earlier portfolio reviews for this client." note="The latest 10 other reviews, newest first.">
          {(rows) => (
            <Table size="small" aria-label="Previous reviews">
              <TableHead><TableRow>
                <TableCell>Review date</TableCell><TableCell>Status</TableCell><TableCell>Proposed by</TableCell><TableCell>Decided on</TableCell>
                <TableCell>Decision note</TableCell>
              </TableRow></TableHead>
              <TableBody>{rows.map((r) => (
                <TableRow key={r.id}>
                  <TableCell><RouterLink to={`/clients/reviews/${r.id}`}>{formatBusinessDate(r.review_date)}</RouterLink></TableCell>
                  <TableCell><Chip size="small" label={REVIEW_STATUS_LABEL[r.status] ?? r.status} /></TableCell>
                  <TableCell>{r.proposer_name || "—"}</TableCell>
                  <TableCell>{r.decided_at ? <><DateTimeText value={r.decided_at} />{r.decided_by_name && ` · ${r.decided_by_name}`}</> : "—"}</TableCell>
                  <TableCell>{r.decision_remarks || "—"}</TableCell>
                </TableRow>
              ))}</TableBody>
            </Table>
          )}
        </ContextSection>

        <ContextSection title="Recent activity" query={activities} isEmpty={(d) => d.results.length === 0}
          empty="No activity is recorded for this client." note={["The latest 10, newest first. Purpose and outcome only.", scope].filter(Boolean).join(" ")}>
          {(page) => (
            <Table size="small" aria-label="Recent activity">
              <TableHead><TableRow>
                <TableCell>When</TableCell><TableCell>Activity</TableCell><TableCell>Purpose</TableCell><TableCell>Outcome</TableCell>
              </TableRow></TableHead>
              <TableBody>{page.results.map((a) => (
                <TableRow key={a.id}>
                  <TableCell><DateTimeText value={a.occurred_at} /></TableCell>
                  <TableCell>{a.kind_name}{a.mode && ` (${a.mode.replace("_", " ").toLowerCase()})`}{a.corrected && <> <Chip size="small" label="corrected" /></>}</TableCell>
                  <TableCell>{a.purpose || "—"}</TableCell><TableCell>{a.outcome || "—"}</TableCell>
                </TableRow>
              ))}</TableBody>
            </Table>
          )}
        </ContextSection>

        <ContextSection title="Open opportunities" query={opportunities} isEmpty={(d) => d.results.length === 0}
          empty="No open opportunities for this client." note={["Open ones only.", scope].filter(Boolean).join(" ")}>
          {(page) => (
            <>
              <Table size="small" aria-label="Open opportunities">
                <TableHead><TableRow>
                  <TableCell>Product</TableCell><TableCell>Potential value</TableCell><TableCell>Expected close</TableCell>
                  <TableCell>Opened</TableCell><TableCell>Last activity</TableCell><TableCell>Status</TableCell>
                </TableRow></TableHead>
                <TableBody>{page.results.map((o) => (
                  <TableRow key={o.id}>
                    <TableCell>{o.product_category_name}</TableCell>
                    <TableCell>{o.potential_value === null ? "—" : inr(o.potential_value)}</TableCell>
                    <TableCell>{o.expected_close ? formatBusinessDate(o.expected_close) : "—"}</TableCell>
                    <TableCell><DateTimeText value={o.opened_at} /></TableCell>
                    <TableCell>{o.last_activity_at ? <DateTimeText value={o.last_activity_at} /> : "No activity logged"}</TableCell>
                    <TableCell><Chip size="small" label="Open" color="info" /></TableCell>
                  </TableRow>
                ))}</TableBody>
              </Table>
              {page.count > page.results.length && (
                <Typography variant="caption" color="text.secondary">Showing {page.results.length} of {page.count}.</Typography>
              )}
            </>
          )}
        </ContextSection>
      </Stack>
    </Box>
  );
}
