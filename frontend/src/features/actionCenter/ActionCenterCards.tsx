/** N6 (27 Oct 2026): RM Daily Action Center cards on Home (Rev 2.1, decision register N6-1).
 * Read-only. Shown only when the build flag is on AND the server answers (its own flag is on),
 * only to RMs (leads.work_own_leads), with the RM's own data. Each card loads on its own: one
 * failing card shows its own error and never blanks the page. */
import { Alert, Box, Button, Chip, List, ListItem, ListItemText, Paper, Stack, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { actionCenterApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { PortfolioUpdatesCard } from "../redemptions/PortfolioUpdatesCard";

/** A 404 means the server-side flag is off (or no employee record): the card stays hidden. */
const hidden = (error: unknown) => error instanceof ApiError && error.status === 404;
const retry = (count: number, error: unknown) => !hidden(error) && count < 2;
const SHOWN = 5;

export function ActionCenterCards() {
  const first = useQuery({ queryKey: ["action-center", "first-call"], queryFn: actionCenterApi.awaitingFirstCall, retry });
  const work = useQuery({ queryKey: ["action-center", "my-work"], queryFn: actionCenterApi.myWork, retry });
  if (hidden(first.error) && hidden(work.error)) return null;
  return (
    <Box sx={{ display: "grid", gap: 2, gridTemplateColumns: { xs: "1fr", md: "repeat(2, minmax(0, 1fr))" } }}>
      {!hidden(first.error) && (
        <Paper component="section" aria-labelledby="ac-first-call" sx={{ p: 2.5 }}>
          <Typography id="ac-first-call" variant="h3" component="h2">Awaiting first call</Typography>
          {first.isError && <ApiErrorAlert error={first.error} />}
          {first.data && (
            <Stack spacing={1} sx={{ mt: 1 }}>
              <Typography variant="body2" color="text.secondary">
                Leads assigned to you with no call yet. The first call is due within {Math.round(first.data.limit_seconds / 3600)} working hours of assignment.
              </Typography>
              {first.data.counts.total === 0 ? (
                <Alert severity="success" variant="outlined">Every assigned lead has had a first call.</Alert>
              ) : (
                <>
                  <Stack direction="row" spacing={1}>
                    <Chip color="error" label={`${first.data.counts.overdue} overdue`} />
                    <Chip color="warning" variant="outlined" label={`${first.data.counts.due} due`} />
                  </Stack>
                  <List dense aria-label="Leads awaiting a first call">
                    {first.data.results.slice(0, SHOWN).map((row) => (
                      <ListItem key={row.lead} disableGutters secondaryAction={
                        <Button size="small" component={RouterLink} to={`/my-leads/${row.lead}`}>Open</Button>}>
                        <ListItemText primary={row.name}
                          secondary={<>{row.state === "OVERDUE" ? "Overdue since " : "Due by "}<DateTimeText value={row.due_at} /></>} />
                      </ListItem>
                    ))}
                  </List>
                  {first.data.counts.total > SHOWN && (
                    <Button component={RouterLink} to="/my-leads" size="small">See all {first.data.counts.total} in My leads</Button>
                  )}
                </>
              )}
            </Stack>
          )}
        </Paper>
      )}
      {!hidden(work.error) && (
        <Paper component="section" aria-labelledby="ac-my-work" sx={{ p: 2.5 }}>
          <Typography id="ac-my-work" variant="h3" component="h2">My work today</Typography>
          {work.isError && <ApiErrorAlert error={work.error} />}
          {work.data && (
            <Stack spacing={1.5} sx={{ mt: 1 }}>
              <Box>
                <Typography variant="subtitle2">Responsibilities</Typography>
                <Typography variant="body2">
                  {work.data.responsibilities.completed} of {work.data.responsibilities.total} done · {work.data.responsibilities.pending} pending · {work.data.responsibilities.overdue} overdue
                </Typography>
              </Box>
              <Box>
                <Typography variant="subtitle2">Tasks assigned to me</Typography>
                <Typography variant="body2">
                  {work.data.tasks.pending} open · {work.data.tasks.overdue} overdue · {work.data.tasks.completed} completed today
                </Typography>
              </Box>
              <Stack direction="row" spacing={1}>
                <Button size="small" component={RouterLink} to="/tasks">Open tasks</Button>
                <Button size="small" component={RouterLink} to="/responsibilities">Open responsibilities</Button>
              </Stack>
            </Stack>
          )}
        </Paper>
      )}
      <PortfolioUpdatesCard />
    </Box>
  );
}
