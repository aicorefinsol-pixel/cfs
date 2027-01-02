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

function taskCreditEmptyMessage(status: string): string {
  if (status === "NO_ACTIVE_PLAN") return "No active task plan is assigned for this date.";
  if (status === "UNAVAILABLE") return "Daily task-credit progress is temporarily unavailable.";
  return "No daily task-credit KPIs apply to your plan on this date.";
}

/** Safe personal summary for Digital Marketing: own visible-task counts and daily task credits only. */
export function MyDailyTaskSummary({
  date,
  title = "My today's performance",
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
    { label: "Completed on this date", value: data.tasks.completed_on_day },
    { label: "Pending now", value: data.tasks.pending_now },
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
        <Typography variant="subtitle1">Daily task-credit progress</Typography>
        {data.task_kpis.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            {taskCreditEmptyMessage(data.task_credit_status)}
          </Typography>
        ) : (
          <Stack spacing={1.5}>
            {data.task_kpis.map((kpi) => {
              const raw = kpi.achievement_pct === null ? NaN : Number(kpi.achievement_pct);
              const progress = Number.isFinite(raw) ? Math.max(0, Math.min(100, raw)) : 0;
              return (
                <Box key={kpi.kpi_code}>
                  <Stack direction="row" justifyContent="space-between" alignItems="baseline" gap={1}>
                    <Typography variant="body2" fontWeight={600}>{kpi.kpi_name}</Typography>
                    <Typography variant="body2" fontWeight={600}>{percentage(kpi.achievement_pct)}</Typography>
                  </Stack>
                  <LinearProgress variant="determinate" value={progress} />
                  <Typography variant="caption" color="text.secondary">
                    {kpi.task_count} tasks · {kpi.on_time_count} on time · {kpi.late_count} late · {kpi.overdue_count} overdue
                  </Typography>
                </Box>
              );
            })}
          </Stack>
        )}

        <Typography variant="caption" color="text.secondary">
          Personal work summary only. This is not the official monthly KRA score.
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
