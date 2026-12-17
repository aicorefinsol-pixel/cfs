/** P3/P4 (27 Oct 2026): the RM's next bookings (7 days) on Home, from the same feed as
 * My Schedule. Read-only; it never counts anything. */
import { Alert, Box, Button, List, ListItem, ListItemText, Paper, Stack, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Link as RouterLink } from "react-router-dom";

import { scheduleApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";
import { SCHEDULE_KEY, istDate, istTime } from "./scheduleTime";

const SHOWN = 5;

export function UpcomingScheduleCard() {
  const today = istDate(new Date());
  const week = istDate(new Date(Date.now() + 6 * 86_400_000));
  const q = useQuery({ queryKey: [...SCHEDULE_KEY, "upcoming", today], queryFn: () => scheduleApi.feed(today, week) });
  const upcoming = (q.data ?? []).filter((e) => e.status === "SCHEDULED" && new Date(e.ends_at).getTime() > Date.now());
  return (
    <Paper component="section" aria-labelledby="upcoming-title" sx={{ p: { xs: 2, sm: 2.5 } }}>
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", mb: 1 }}>
        <Typography id="upcoming-title" variant="h3" component="h2">Upcoming schedule</Typography>
        <Button component={RouterLink} to="/crm/my-schedule" size="small">Open my schedule</Button>
      </Stack>
      {q.isError && <ApiErrorAlert error={q.error} />}
      {q.data && upcoming.length === 0 && <Alert severity="info" variant="outlined">Nothing booked for the next 7 days.</Alert>}
      {upcoming.length > 0 && (
        <List dense aria-label="Upcoming bookings">
          {upcoming.slice(0, SHOWN).map((e) => (
            <ListItem key={`${e.kind}-${e.id}`} disableGutters>
              <ListItemText primary={`${e.kind === "IAP" ? "IAP · " : ""}${e.title}`}
                secondary={`${formatBusinessDate(istDate(e.starts_at))}, ${istTime(e.starts_at)} IST${e.client ? ` · ${e.client.name}` : e.lead ? ` · ${e.lead.name}` : e.iap ? ` · ${e.iap.company}` : ""}`} />
            </ListItem>
          ))}
        </List>
      )}
      {upcoming.length > SHOWN && <Box><Typography variant="caption">and {upcoming.length - SHOWN} more</Typography></Box>}
    </Paper>
  );
}
