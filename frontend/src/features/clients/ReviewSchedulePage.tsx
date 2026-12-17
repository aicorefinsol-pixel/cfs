import { Alert, Button, Chip, Skeleton, Stack, Tab, Table, TableBody, TableCell, TableHead, TableRow, Tabs, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router-dom";

import { clientsApi } from "../../api/endpoints";
import { useAuth } from "../../app/AuthProvider";
import type { ReviewScheduleRow, ReviewScheduleState } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";
import { istToday } from "../crm/rmDaily";
import { REVIEW_STATUS_LABEL } from "./PortfolioReviewDetailPage";

type Filter = "ALL" | ReviewScheduleState;
const EMPTY: Record<Filter, string> = {
  ALL: "You have no active clients yet.",
  due: "No client is due for a review this month.",
  overdue: "No client is overdue for a review.",
  in_progress: "You have no review in progress.",
  submitted: "No review is waiting for approval.",
};
const STATE_CHIP: Record<ReviewScheduleRow["state"], { label: string; color: "default" | "warning" | "error" | "info" | "success" }> = {
  overdue: { label: "Overdue", color: "error" },
  due: { label: "Due this month", color: "warning" },
  in_progress: { label: "In progress", color: "info" },
  submitted: { label: "Awaiting approval", color: "success" },
  not_due: { label: "Not due", color: "default" },
};

/** 31 Oct 2026: the RM's own clients with the due date of their next portfolio review. Dates and
 * statuses come from the backend (rolling 3-month cycle, the same rule R13 uses); this page only
 * lists them and sends the RM to the existing review screen. */
export function ReviewSchedulePage() {
  const { user } = useAuth();
  const isRelationshipManager = Boolean(user?.roles?.includes("Relationship Manager"));
  const pageTitle = isRelationshipManager ? "Review Portfolio Summary" : "Review schedule";
  const [filter, setFilter] = useState<Filter>("ALL");
  const navigate = useNavigate();
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ["review-schedule", filter],
    queryFn: () => clientsApi.reviewSchedule(filter === "ALL" ? {} : { state: filter }),
  });
  const start = useMutation({
    mutationFn: (clientId: number) => clientsApi.createReview(clientId, istToday(), ""),
    onSuccess: async (review) => {
      await qc.invalidateQueries({ queryKey: ["review-schedule"] });
      navigate(`/clients/reviews/${review.id}`);
    },
  });
  const rows = query.data?.results ?? [];
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">{pageTitle}</Typography>
      <Typography variant="body2" color="text.secondary">
        Each client is due for a portfolio review three months after their last approved review (or after they joined). A review counts
        towards your R13 score once it is approved.
      </Typography>
      <Tabs value={filter} onChange={(_, v) => setFilter(v)} aria-label="Review filter">
        <Tab value="ALL" label="All" />
        <Tab value="due" label="Due" />
        <Tab value="overdue" label="Overdue" />
        <Tab value="in_progress" label="In progress" />
        <Tab value="submitted" label="Submitted" />
      </Tabs>
      {query.isError && <ApiErrorAlert error={query.error} />}
      <ApiErrorAlert error={start.error} />
      {query.isLoading && <Skeleton variant="rounded" height={160} aria-label="Loading review schedule" />}
      {!query.isLoading && !query.isError && rows.length === 0 && <Alert severity="info">{EMPTY[filter]}</Alert>}
      {rows.length > 0 && (
        <Table size="small" aria-label="Review schedule table">
          <TableHead><TableRow>
            <TableCell>Client</TableCell><TableCell>Last approved review</TableCell><TableCell>Due date</TableCell>
            <TableCell>Days overdue</TableCell><TableCell>Status</TableCell><TableCell>Counts for this month's R13</TableCell><TableCell>Action</TableCell>
          </TableRow></TableHead>
          <TableBody>{rows.map((r) => {
            const chip = STATE_CHIP[r.state];
            return (
              <TableRow key={r.client} aria-label={`Client ${r.client_code}`}>
                <TableCell>
                  <RouterLink to={`/clients/${r.client}`}>{r.client_code}</RouterLink> — {r.client_name}
                </TableCell>
                <TableCell>{r.last_approved_review_date ? formatBusinessDate(r.last_approved_review_date) : "Never reviewed"}</TableCell>
                <TableCell>{formatBusinessDate(r.due_on)}</TableCell>
                <TableCell>{r.days_overdue > 0 ? r.days_overdue : "—"}</TableCell>
                <TableCell>
                  <Chip size="small" label={chip.label} color={chip.color} variant={chip.color === "default" ? "outlined" : "filled"} />
                  {r.open_review_status && (
                    <Typography variant="caption" component="div">
                      {REVIEW_STATUS_LABEL[r.open_review_status as keyof typeof REVIEW_STATUS_LABEL] ?? r.open_review_status}
                    </Typography>
                  )}
                </TableCell>
                <TableCell>{r.reviewed_this_month ? "Reviewed this month" : r.counts_in_current_r13_month ? "Yes — not yet reviewed" : "No"}</TableCell>
                <TableCell>
                  {r.allowed_action === "start" && (
                    <Button size="small" variant="outlined" disabled={start.isPending} onClick={() => start.mutate(r.client)}
                      aria-label={`Start review for ${r.client_code}`}>Start review</Button>
                  )}
                  {r.allowed_action === "resume" && r.open_review !== null && (
                    <Button size="small" variant="contained" component={RouterLink} to={`/clients/reviews/${r.open_review}`}
                      aria-label={`Resume review for ${r.client_code}`}>Resume</Button>
                  )}
                  {r.allowed_action === "view" && r.open_review !== null && (
                    <Button size="small" component={RouterLink} to={`/clients/reviews/${r.open_review}`}
                      aria-label={`View review for ${r.client_code}`}>View</Button>
                  )}
                </TableCell>
              </TableRow>
            );
          })}</TableBody>
        </Table>
      )}
    </Stack>
  );
}
