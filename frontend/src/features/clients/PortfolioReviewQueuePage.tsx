import { Alert, Card, CardContent, Chip, Stack, Tab, Tabs, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { clientsApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { REVIEW_STATUS_LABEL } from "./PortfolioReviewDetailPage";

type Tab = "ALL" | "SUBMITTED" | "RECOMMENDED";
const EMPTY: Record<Tab, string> = {
  ALL: "No proposals are waiting for an Admin.",
  SUBMITTED: "No submitted proposals are waiting for a decision.",
  RECOMMENDED: "No earlier-recommended proposals are waiting for a decision.",
};

/** Single-Admin portfolio review (31 Oct 2026): one queue for the Admin - SUBMITTED (and
 * resubmitted) proposals to accept or return for changes, plus reviews recommended before the
 * single-Admin workflow, which can still be accepted or returned. The decision itself is taken on
 * the review page, with the complete package in view; the server re-checks who may act (a Boss
 * never does, nobody decides their own proposal). */
export function PortfolioReviewQueuePage() {
  const [tab, setTab] = useState<Tab>("ALL");
  const queue = useQuery({
    queryKey: ["portfolio-review-queue", tab],
    queryFn: () => clientsApi.reviewQueue(tab === "ALL" ? undefined : tab),
  });
  const rows = queue.data?.results ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Portfolio reviews</Typography>
      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="Review queue">
        <Tab value="ALL" label="All" />
        <Tab value="SUBMITTED" label="Awaiting decision" />
        <Tab value="RECOMMENDED" label="Recommended earlier" />
      </Tabs>
      {queue.isError && <ApiErrorAlert error={queue.error} />}
      {!queue.isLoading && !queue.isError && rows.length === 0 && <Alert severity="info">{EMPTY[tab]}</Alert>}
      {rows.map((r) => (
        <Card key={r.id} variant="outlined" component="section" aria-label={`Review ${r.id}`}><CardContent>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <Typography variant="subtitle1">
              <RouterLink to={`/clients/reviews/${r.id}`}>{r.client_code} — review of {r.review_date}</RouterLink>
            </Typography>
            <Chip size="small" label={REVIEW_STATUS_LABEL[r.status]} />
            {(r.revisions_count ?? 0) > 1 && <Chip size="small" variant="outlined" label={`resubmission · round ${r.revisions_count}`} />}
          </Stack>
          <Typography variant="body2">
            Proposed by {r.proposer_name || "—"} · submitted <DateTimeText value={r.submitted_at} />
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {r.capabilities?.can_accept || r.capabilities?.can_return
              ? "Open the review to decide."
              : "You cannot act on this review (your own proposal or your client)."}
          </Typography>
        </CardContent></Card>
      ))}
    </Stack>
  );
}
