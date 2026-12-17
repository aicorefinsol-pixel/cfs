import { Alert, Box, Button, Card, CardContent, Skeleton, Stack, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { completionApi, percentText } from "./completionApi";
import { LabelBadge, Warnings } from "./CompletionParts";

/** Package 4: the RM's Portfolio Review Completion for the current quarter, shown beside (never inside)
 * the KRA figures. Report only. While the feature is off the server answers 404 and nothing is drawn. */
export function PortfolioReviewCompletionCard() {
  const q = useQuery({ queryKey: ["prc", "me", "current"], queryFn: () => completionApi.mine(), retry: false });
  if (q.isError) {
    const status = q.error instanceof ApiError ? q.error.status : 0;
    if (status === 404 || status === 403) return null; // off, or not an RM: no card
    return <ApiErrorAlert error={q.error} />;
  }
  if (q.isPending) return <Skeleton variant="rounded" height={120} aria-label="Loading Portfolio Review Completion" />;
  const data = q.data;
  return (
    <Card variant="outlined" component="section" aria-label="Portfolio Review Completion">
      <CardContent>
        <Stack spacing={1.5}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
            <Typography variant="h3" component="h2">Portfolio Review Completion · {data.quarter}</Typography>
            {data.available && <LabelBadge status={data.summary.quarter_status} snapshot={data.snapshot} />}
          </Stack>
          {!data.available && <Alert severity="info">{data.message}</Alert>}
          {data.available && (
            <>
              <Box>
                {data.summary.denominator === 0 ? (
                  <Typography variant="h4" component="p">{percentText(data.summary)}</Typography>
                ) : (
                  <Typography variant="h4" component="p">
                    {data.summary.completed} of {data.summary.denominator} clients completed · {percentText(data.summary)}
                  </Typography>
                )}
                <Typography variant="body2" color="text.secondary">
                  {data.summary.pending} pending{data.summary.is_final ? "" : " so far"} · counted from your clients at the start of the quarter; each client counts once
                  when an Admin approves a review of theirs during the quarter. This is a report and does not change your KRA score.
                </Typography>
              </Box>
              <Warnings warnings={data.warnings} />
              <Box><Button component={RouterLink} to="/crm/portfolio-review-completion" variant="outlined" size="small">Open quarter tracker</Button></Box>
            </>
          )}
        </Stack>
      </CardContent>
    </Card>
  );
}
