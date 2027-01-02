import {
  Alert,
  Box,
  Button,
  Divider,
  LinearProgress,
  Paper,
  Stack,
  Typography,
} from "@mui/material";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import type { DailySelfTaskFigures } from "../../api/types";
import { formatBusinessDate } from "../../components/DateTimeText";
import { useMySelfSummary } from "./api";

interface Props {
  date: string;
  title?: string;
  showLink?: boolean;
}

function percentage(value: string | null): string {
  if (value === null) return "—";
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(1)}%` : "—";
}

function progressValue(value: string | null): number {
  if (value === null) return 0;
  const number = Number(value);
  return Number.isFinite(number) ? Math.max(0, Math.min(100, number)) : 0;
}

function taskCreditEmptyMessage(status: string): string {
  if (status === "NO_ACTIVE_PLAN") return "No active task plan is assigned for this date.";
  if (status === "UNAVAILABLE") return "Daily task-credit progress is temporarily unavailable.";
  return "No daily task-credit KPIs apply to your plan on this date.";
}

function TaskCreditFigures({
  label,
  figures,
}: {
  label: string;
  figures: DailySelfTaskFigures;
}) {
  return (
    <Box sx={{ flex: 1, minWidth: 190 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="baseline" gap={1}>
        <Typography variant="body2" color="text.secondary">{label}</Typography>
        <Typography variant="body2" fontWeight={600}>{percentage(figures.achievement_pct)}</Typography>
      </Stack>
      <LinearProgress variant="determinate" value={progressValue(figures.achievement_pct)} />
      <Typography variant="caption" color="text.secondary">
        {figures.task_count} tasks · {figures.on_time_count} on time · {figures.late_count} late · {figures.overdue_count} overdue
      </Typography>
    </Box>
  );
}

/** Safe personal summary: only the employee's own visible assigned tasks and their task credits. */
export function MyDailyTaskSummary({
  date,
  title = "My performance",
  showLink = false,
}: Props) {
  const summary = useMySelfSummary(date);

  if (summary.isLoading) {
    return (
      <Paper component="section" aria-label={title} sx={{ p: 2 }}>
        <Stack spacing={1}>
          <Typography variant="h6" component="h2">{title}</Typography>
          <LinearProgress aria-label="Loading daily task summary" />
        </Stack>
      </Paper>
    );
  }

  if (summary.error) {
    const message = summary.error instanceof ApiError
      ? summary.error.message
      : "Your personal task summary could not be loaded.";
    return <Alert severity="error" role="alert">{message}</Alert>;
  }

  const data = summary.data;
  if (!data) return null;

  const counts = [
    { label: "Completed on date", value: data.tasks.completed_on_day },
    { label: "Completed month-to-date", value: data.tasks.completed_month_to_date },
    { label: "Open now", value: data.tasks.open_now },
    { label: "Overdue now", value: data.tasks.overdue_now },
  ];

  return (
    <Paper component="section" aria-label={title} sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Stack direction="row" justifyContent="space-between" alignItems="baseline" flexWrap="wrap" gap={1}>
          <Typography variant="h6" component="h2">{title}</Typography>
          <Typography variant="caption" color="text.secondary">{formatBusinessDate(data.date)}</Typography>
        </Stack>

        <Stack direction="row" spacing={3} useFlexGap flexWrap="wrap">
          {counts.map((item) => (
            <Box key={item.label} sx={{ minWidth: 110 }}>
              <Typography variant="body2" color="text.secondary">{item.label}</Typography>
              <Typography variant="h4" component="p">{item.value}</Typography>
            </Box>
          ))}
        </Stack>

        <Divider />
        <Typography variant="subtitle1">Task-credit achievement</Typography>
        {data.task_kpis.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            {taskCreditEmptyMessage(data.task_credit_status)}
          </Typography>
        ) : (
          <Stack spacing={2}>
            {data.task_kpis.map((kpi) => (
              <Box key={kpi.kpi_code}>
                <Typography variant="body2" fontWeight={600} sx={{ mb: 1 }}>{kpi.kpi_name}</Typography>
                <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
                  <TaskCreditFigures label="Daily achievement" figures={kpi.daily} />
                  <TaskCreditFigures label="Month-to-date achievement" figures={kpi.month_to_date} />
                </Stack>
              </Box>
            ))}
          </Stack>
        )}

        <Typography variant="caption" color="text.secondary">
          This is your personal daily and month-to-date task performance, calculated only from tasks visible to you. The official monthly KRA score is not shown in this view.
        </Typography>
        {showLink && (
          <Box>
            <Button component={RouterLink} to="/daily-progress" size="small">
              Open daily progress
            </Button>
          </Box>
        )}
      </Stack>
    </Paper>
  );
}
