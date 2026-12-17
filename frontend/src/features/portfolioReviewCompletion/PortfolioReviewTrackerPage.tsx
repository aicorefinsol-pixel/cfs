import { Alert, Box, Link, MenuItem, Skeleton, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatIST } from "../../components/DateTimeText";
import { completionApi, percentText, STATUS_LABEL } from "./completionApi";
import type { CompletionStatus, QuarterTracker } from "./completionApi";
import { LabelBadge, QUARTER_STATUS_TEXT, StatusChip, Warnings } from "./CompletionParts";

const ORDER: CompletionStatus[] = ["COMPLETED", "CORRECTION_REQUIRED", "AWAITING_ADMIN", "IN_PROGRESS", "NOT_STARTED"];

function reviewLink(clientId: number, reviewId: number | null) {
  return reviewId ? `/clients/reviews/${reviewId}` : `/clients/${clientId}`;
}

function Tracker({ data }: { data: QuarterTracker }) {
  const counts = ORDER.map((s) => ({ s, n: data.clients.filter((c) => c.status === s).length }));
  const { summary } = data;
  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Typography variant="h3" component="h2">{data.rm.name} · {data.quarter}</Typography>
        <LabelBadge status={summary.quarter_status} snapshot={data.snapshot} />
      </Stack>
      <Typography variant="body2" color="text.secondary">
        Quarter {formatIST(data.window_start)} to {formatIST(data.window_end)} (the end date is the first day of the next quarter, IST).
        The client list is frozen at the quarter start ({data.snapshot.client_count} clients, taken {formatIST(data.snapshot.taken_at)}).
      </Typography>
      <Warnings warnings={data.warnings} />
      <Box component="section" aria-label="Completion summary">
        <Typography variant="h4" component="p">
          {summary.denominator === 0 ? percentText(summary) : `${summary.completed} of ${summary.denominator} completed · ${percentText(summary)}`}
        </Typography>
        <Typography variant="body2" color="text.secondary">{summary.pending} pending. Report only: this does not change the KRA score.</Typography>
        <Stack direction="row" spacing={1} flexWrap="wrap" sx={{ mt: 1 }}>
          {counts.map(({ s, n }) => (
            <Stack key={s} direction="row" spacing={0.5} alignItems="center"><StatusChip status={s} /><Typography variant="caption" aria-label={`${STATUS_LABEL[s]} count`}>{n}</Typography></Stack>
          ))}
        </Stack>
      </Box>
      {data.clients.length === 0 ? (
        <Alert severity="info">No client was in this RM's frozen list at the start of the quarter.</Alert>
      ) : (
        <Table size="small" aria-label="Clients of the quarter">
          <TableHead><TableRow><TableCell>Client</TableCell><TableCell>Status</TableCell><TableCell>Approved</TableCell><TableCell>Review</TableCell></TableRow></TableHead>
          <TableBody>
            {data.clients.map((c) => (
              <TableRow key={c.client_id}>
                <TableCell>{c.client_code} · {c.client_name}</TableCell>
                <TableCell><StatusChip status={c.status} />{c.note && <Typography variant="caption" display="block" color="text.secondary">{c.note}</Typography>}</TableCell>
                <TableCell>{c.approved_at ? formatIST(c.approved_at) : "—"}{c.approvals_in_quarter > 1 ? ` (${c.approvals_in_quarter} approvals, counted once)` : ""}</TableCell>
                <TableCell>
                  <Link component={RouterLink} to={reviewLink(c.client_id, c.open_review_id ?? c.approved_review_id)}>
                    {c.open_review_id ? "Open review" : c.approved_review_id ? "View approved review" : "Client"}
                  </Link>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {data.added_after_quarter_start.length > 0 && (
        <Box component="section" aria-label="Added after the quarter start">
          <Typography variant="h4" component="h3">Added after the quarter start</Typography>
          <Typography variant="body2" color="text.secondary">For information only: these clients were assigned during the quarter and are not counted in the denominator.</Typography>
          <Table size="small" aria-label="Clients added after the quarter start">
            <TableHead><TableRow><TableCell>Client</TableCell><TableCell>Assigned</TableCell><TableCell>Status</TableCell></TableRow></TableHead>
            <TableBody>
              {data.added_after_quarter_start.map((c) => (
                <TableRow key={c.client_id}>
                  <TableCell>{c.client_code} · {c.client_name}</TableCell>
                  <TableCell>{formatIST(c.assigned_at)}{c.still_assigned ? "" : " (since reassigned)"}</TableCell>
                  <TableCell>{STATUS_LABEL[c.status]}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
    </Stack>
  );
}

/** Package 4: the automatic quarterly tracker. An RM sees their own list; an Admin opens one RM's by id.
 * Everything is read from the server (statuses come from the workflow records, never from the RM). */
export function PortfolioReviewTrackerPage() {
  const { employeeId } = useParams();
  const [quarter, setQuarter] = useState<string | undefined>(undefined);
  const list = useQuery({ queryKey: ["prc", "quarters"], queryFn: () => completionApi.quarters(), retry: false });
  const chosen = quarter ?? list.data?.current;
  const data = useQuery({
    queryKey: ["prc", employeeId ?? "me", chosen],
    queryFn: () => (employeeId ? completionApi.rm(Number(employeeId), chosen) : completionApi.mine(chosen)),
    enabled: list.isSuccess, retry: false,
  });
  const notFound = (e: unknown) => e instanceof ApiError && e.status === 404;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Portfolio Review Completion</Typography>
      {(list.isError && notFound(list.error)) || (data.isError && notFound(data.error)) ? (
        <Alert severity="info">The quarterly tracker is not available.</Alert>
      ) : (
        <>
          {list.data && (
            <TextField select size="small" label="Quarter" value={chosen ?? ""} onChange={(e) => setQuarter(e.target.value)} sx={{ maxWidth: 260 }}>
              {list.data.quarters.map((o) => (
                <MenuItem key={o.quarter} value={o.quarter}>{o.quarter}{` · ${QUARTER_STATUS_TEXT[o.quarter_status]}`}</MenuItem>
              ))}
            </TextField>
          )}
          {(list.isPending || data.isPending) && !list.isError && <Skeleton variant="rounded" height={160} aria-label="Loading tracker" />}
          {list.isError && !notFound(list.error) && <ApiErrorAlert error={list.error} />}
          {data.isError && !notFound(data.error) && <ApiErrorAlert error={data.error} />}
          {data.data && !data.data.available && <Alert severity="info">{data.data.message}</Alert>}
          {data.data && data.data.available && <Tracker data={data.data} />}
        </>
      )}
    </Stack>
  );
}
