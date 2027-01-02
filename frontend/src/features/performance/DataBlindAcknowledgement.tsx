import { Alert, Button, List, ListItem, ListItemText, Paper, Stack, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { monthName } from "./labels";

/** Only the identity of a month: the server sends nothing else to this screen. */
interface PendingMonth { id: number; year: number; month: number; }

const KEY = ["performance", "blind-acknowledgements"];

/** For a user who may not see KRA information: acknowledge a finalized month without seeing it. */
export function DataBlindAcknowledgement({
  headlineScoreVisible = false,
}: {
  headlineScoreVisible?: boolean;
}) {
  const qc = useQueryClient();
  const pending = useQuery({ queryKey: KEY, queryFn: () => api<PendingMonth[]>("/performance/my/kra-acknowledgements/") });
  const acknowledge = useMutation({
    mutationFn: (id: number) => api<void>(`/performance/my/kra-acknowledgements/${id}/`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
  return (
    <Paper component="section" aria-label="KRA acknowledgement" sx={{ p: 2 }}>
      <Stack spacing={1}>
        <Typography variant="h6" component="h3">KRA acknowledgement</Typography>
        <Typography variant="body2" color="text.secondary">
          {headlineScoreVisible
            ? "Your monthly headline score is shown above. Detailed KPI/component breakdowns and annual totals remain unavailable. Acknowledging a finalized month does not change its result."
            : "Your KRA results are not available to your account. You can still acknowledge a finalized month; this does not show or change any result."}
        </Typography>
        {pending.isError && <ApiErrorAlert error={pending.error} />}
        <ApiErrorAlert error={acknowledge.error} />
        {pending.data && pending.data.length === 0 && <Alert severity="info">No month is waiting for your acknowledgement.</Alert>}
        {pending.data && pending.data.length > 0 && (
          <List dense aria-label="Months awaiting acknowledgement">
            {pending.data.map((m) => (
              <ListItem key={m.id} disableGutters secondaryAction={
                <Button size="small" variant="contained" disabled={acknowledge.isPending} onClick={() => acknowledge.mutate(m.id)}>Acknowledge</Button>}>
                <ListItemText primary={`${monthName(m.month)} ${m.year}`} />
              </ListItem>
            ))}
          </List>
        )}
      </Stack>
    </Paper>
  );
}
