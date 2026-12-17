import { Alert, Box, Link, Skeleton, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useAuth } from "../../app/AuthProvider";
import { PERM } from "../../api/types";
import { completionApi, percentText } from "./completionApi";
import { LabelBadge } from "./CompletionParts";

/** Package 4: every RM's Portfolio Review Completion for the current quarter, on the RM dashboards
 * page. Summaries only; the client-level tracker opens for those who may see client lists (never a
 * Boss). Report only. While the feature is off the server answers 404 and nothing is drawn. */
export function RmCompletionOverview() {
  const { hasPerm, user } = useAuth();
  const q = useQuery({ queryKey: ["prc", "rms", "current"], queryFn: () => completionApi.rms(), retry: false });
  const canOpen = !(user?.roles as readonly string[] | undefined)?.includes("Boss") && (hasPerm(PERM.manageAllClients) || hasPerm(PERM.viewAllClients));
  if (q.isError) {
    const status = q.error instanceof ApiError ? q.error.status : 0;
    if (status === 404 || status === 403) return null;
    return <ApiErrorAlert error={q.error} />;
  }
  if (q.isPending) return <Skeleton variant="rounded" height={100} aria-label="Loading Portfolio Review Completion" />;
  const data = q.data;
  return (
    <Box component="section" aria-label="Portfolio Review Completion by RM">
      <Stack spacing={1}>
        <Typography variant="h3" component="h2">Portfolio Review Completion · {data.quarter}</Typography>
        {data.available && data.quarter_status && <LabelBadge status={data.quarter_status} />}
        <Typography variant="caption" color="text.secondary">Report only; it does not change any KRA score. Each client counts once per quarter.</Typography>
        {!data.available && <Alert severity="info">{data.message}</Alert>}
        {data.available && data.rms.length === 0 && <Alert severity="info">No quarter-start snapshot exists yet.</Alert>}
        {data.available && data.unresolved_clients && data.unresolved_clients.length > 0 && (
          <Alert severity="warning" aria-label="Unresolved clients (Admin only)">
            Admin only: {data.unresolved_clients.length} client(s) have no proven assignment at the quarter start and belong to no RM
            (client ids {data.unresolved_clients.map((c) => c.client_id).join(", ")}).
          </Alert>
        )}
        {data.available && data.rms.length > 0 && (
          <Table size="small" aria-label="Portfolio Review Completion by RM">
            <TableHead><TableRow><TableCell>RM</TableCell><TableCell>Completed</TableCell><TableCell>Percentage</TableCell><TableCell>Basis</TableCell></TableRow></TableHead>
            <TableBody>
              {data.rms.map((r) => (
                <TableRow key={r.rm.id}>
                  <TableCell>{canOpen ? <Link component={RouterLink} to={`/crm/portfolio-review-completion/${r.rm.id}`}>{r.rm.name}</Link> : r.rm.name}</TableCell>
                  <TableCell>{r.summary.completed} of {r.summary.denominator}</TableCell>
                  <TableCell>{percentText(r.summary)}</TableCell>
                  <TableCell>
                    <LabelBadge status={r.summary.quarter_status} snapshot={r.snapshot} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Stack>
    </Box>
  );
}
