/** Home widget for RMs: today's calls, meetings and follow-ups at a glance, with a link to the
 * full daily tracker on My dashboard. Rendered by HomePage only for crm.work_own_activities
 * (the RM); it reads the signed-in RM's own figures only. */
import ArrowForwardIcon from "@mui/icons-material/ArrowForward";
import { Alert, Box, Button, Paper, Stack, Tooltip, Typography } from "@mui/material";
import { Link as RouterLink } from "react-router-dom";

import type { RmDaySummary } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DayKpiCard, DaySkeleton, Eyebrow, cardGrid, glanceMetrics, istToday, longDate, planNote, useRmDay } from "./rmDaily";

export function RmDailySummary() {
  const today = istToday();
  const q = useRmDay(today);
  const s = q.data;
  return (
    <Paper component="section" aria-labelledby="rm-today-title" sx={{ p: { xs: 2, sm: 3 } }}>
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: 1.5, mb: 2 }}>
        <Box>
          <Eyebrow>Today · {longDate(today)}</Eyebrow>
          <Typography id="rm-today-title" variant="h3" component="h2">My day</Typography>
        </Box>
        <Button component={RouterLink} to="/crm/my-dashboard" variant="outlined" endIcon={<ArrowForwardIcon />}>
          Open my dashboard
        </Button>
      </Stack>

      {q.isLoading && <DaySkeleton cards={3} />}
      {q.isError && <ApiErrorAlert error={q.error} />}
      {s === null && (
        <Alert severity="info">Your login is not linked to an employee record, so your daily summary is not available.</Alert>
      )}
      {s && (
        <Stack spacing={2}>
          {planNote(s) && <Alert severity="info" variant="outlined">{planNote(s)}</Alert>}
          {!s.is_working_day && (
            <Alert severity="info" variant="outlined">Today is not a working day on the company calendar, so there is no daily target.</Alert>
          )}
          <Box sx={{ ...cardGrid, gridTemplateColumns: { xs: "1fr", sm: "repeat(3, minmax(0, 1fr))" } }}>
            {glanceMetrics(s).map((m) => <DayKpiCard key={m.code} metric={m} />)}
            <FollowUpsCard summary={s} />
          </Box>
        </Stack>
      )}
    </Paper>
  );
}

/** Follow-ups open at the start of the day (due today or already overdue) and how many of
 * them had a call logged today. Completion is not recorded, so it is never claimed. */
export function FollowUpsCard({ summary, dayLabel = "today" }: { summary: RmDaySummary; dayLabel?: string }) {
  const f = summary.follow_ups;
  if (!f) return null;
  const open = f.open_at_start.due_on_day + f.open_at_start.overdue;
  const acted = f.action_recorded_on_day.due_on_day + f.action_recorded_on_day.overdue;
  return (
    <Paper component="section" aria-label="Lead follow-ups" sx={{ p: 2.25, minWidth: 0, display: "flex", flexDirection: "column", gap: 0.75 }}>
      <Tooltip arrow title="Follow-ups open at the start of the day: due on the day, or already overdue. A call logged on the lead that day is shown as an action recorded; the system does not record follow-up completion.">
        <span><Eyebrow>Lead follow-ups</Eyebrow></span>
      </Tooltip>
      <Typography component="p" sx={{ fontSize: "2rem", fontWeight: 600, lineHeight: 1.1 }} aria-label="Follow-ups open">{open}</Typography>
      <Typography variant="body2" color="text.secondary">
        {f.open_at_start.due_on_day} due {dayLabel} · {f.open_at_start.overdue} overdue
      </Typography>
      <Typography variant="body2"><strong>{acted}</strong> of {open} with a call logged {dayLabel}</Typography>
      {f.queue && (
        <Typography variant="caption" color="text.secondary">
          Right now: {f.queue.overdue} overdue · {f.queue.today} later today · {f.queue.upcoming} upcoming
        </Typography>
      )}
    </Paper>
  );
}
