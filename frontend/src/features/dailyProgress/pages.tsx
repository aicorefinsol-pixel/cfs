/** Daily KRA progress screens.
 * - /daily-progress                      my own day (every login with an employee record)
 * - /daily-progress/team                 the team list for a date (HR / Admin / Boss; the API decides)
 * - /daily-progress/team/:employeeId     one employee's day (same readers)
 * The routes only need a sign-in. Who may see what is the API's decision: a 403 / 404 is shown as a
 * plain message even when the route was reached (hiding a menu entry is only a convenience).
 */

import {
  Alert,
  Box,
  Button,
  MenuItem,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";

import { useQuery } from "@tanstack/react-query";
import {
  Link as RouterLink,
  useParams,
  useSearchParams,
} from "react-router-dom";

import { departmentsApi } from "../../api/endpoints";
import { useAuth } from "../../app/AuthProvider";
import { istToday } from "../../app/businessDate";
import { PageHeader } from "../../components/PageHeader";
import { formatBusinessDate } from "../../components/DateTimeText";

import {
  readErrorMessage,
  useEmployeeDay,
  useMyDay,
  useTeamDay,
} from "./api";

import { DayView } from "./DayView";
import { MyDailyTaskSummary } from "./MyDailyTaskSummary";

import {
  amount,
  KPI_STATUS_LABEL,
  percent,
  PLAN_STATE_LABEL,
} from "./labels";


const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;


/* -------------------------------------------------------------------------- */
/* Date handling                                                              */
/* -------------------------------------------------------------------------- */

/** The business date in the URL (?date=), IST today by default; never later than today. */
function useDay(): [string, (next: string) => void, string] {
  const [params, setParams] = useSearchParams();

  const today = istToday();
  const raw = params.get("date") ?? "";

  const date =
    DATE_RE.test(raw) && raw <= today
      ? raw
      : today;

  const set = (next: string) => {
    setParams(
      (current) => {
        const copy = new URLSearchParams(current);

        if (DATE_RE.test(next)) {
          copy.set("date", next);
        } else {
          copy.delete("date");
        }

        return copy;
      },
      { replace: true },
    );
  };

  return [date, set, today];
}


/* -------------------------------------------------------------------------- */
/* Date field                                                                 */
/* -------------------------------------------------------------------------- */

function DateField({
  date,
  today,
  onChange,
}: {
  date: string;
  today: string;
  onChange: (next: string) => void;
}) {
  return (
    <TextField
      type="date"
      label="Date"
      value={date}
      onChange={(e) => e.target.value && onChange(e.target.value)}
      InputLabelProps={{ shrink: true }}
      inputProps={{ max: today }}
      sx={{ maxWidth: 200 }}
    />
  );
}


/* -------------------------------------------------------------------------- */
/* Error display                                                              */
/* -------------------------------------------------------------------------- */

function Failure({ error }: { error: unknown }) {
  return (
    <Alert severity="error" role="alert">
      {readErrorMessage(error)}
    </Alert>
  );
}


/* -------------------------------------------------------------------------- */
/* My daily progress                                                          */
/* -------------------------------------------------------------------------- */

export function MyDailyProgressPage() {
  const { user } = useAuth();
  if (user?.roles.includes("Digital Marketing Executive")) {
    return <DigitalMarketingDailyProgressPage />;
  }
  return <StandardMyDailyProgressPage />;
}

function DigitalMarketingDailyProgressPage() {
  const [date, setDate, today] = useDay();
  return (
    <Stack spacing={2}>
      <PageHeader
        eyebrow="Performance"
        title="My daily progress"
        subtitle="A personal summary of your visible assigned work and daily task credits. Official monthly KRA scores and confidential client details are not shown here."
        actions={<DateField date={date} today={today} onChange={setDate} />}
      />
      <MyDailyTaskSummary date={date} title="My daily task performance" />
    </Stack>
  );
}

function StandardMyDailyProgressPage() {
  const [date, setDate, today] = useDay();
  const day = useMyDay(date);

  return (
    <Stack spacing={2}>
      <PageHeader
        eyebrow="Performance"
        title="My daily progress"
        subtitle={`Your progress against your monthly KRA targets for ${formatBusinessDate(date)}. Targets are the approved monthly targets spread over your eligible working days.`}
        actions={
          <DateField
            date={date}
            today={today}
            onChange={setDate}
          />
        }
      />

      {day.isLoading && (
        <Typography color="text.secondary">
          Loading...
        </Typography>
      )}

      {day.error && (
        <Failure error={day.error} />
      )}

      {day.data && (
        <DayView
          view={day.data}
          own
        />
      )}
    </Stack>
  );
}


/* -------------------------------------------------------------------------- */
/* Team daily progress                                                        */
/* -------------------------------------------------------------------------- */

export function TeamDailyProgressPage() {
  const [params, setParams] = useSearchParams();
  const [date, setDate, today] = useDay();

  const department = params.get("department") ?? "";

  const team = useTeamDay(date, department);

  const { data: departments = [] } = useQuery({
    queryKey: ["departments"],
    queryFn: departmentsApi.list,
  });

  const setDepartment = (value: string) =>
    setParams(
      (current) => {
        const copy = new URLSearchParams(current);

        if (value) {
          copy.set("department", value);
        } else {
          copy.delete("department");
        }

        return copy;
      },
      { replace: true },
    );

  const search = `?date=${date}`;

  return (
    <Stack spacing={2}>
      <PageHeader
        eyebrow="Performance"
        title="Team daily progress"
        subtitle={`Where each employee stands against their monthly KRA targets for ${formatBusinessDate(date)}. You see only the employees you are allowed to read.`}
        actions={
          <Stack direction="row" spacing={1}>
            <TextField
              select
              label="Department"
              value={department}
              onChange={(e) => setDepartment(e.target.value)}
              sx={{ minWidth: 180 }}
            >
              <MenuItem value="">
                All departments
              </MenuItem>

              {departments.map((d) => (
                <MenuItem
                  key={d.id}
                  value={String(d.id)}
                >
                  {d.name}
                </MenuItem>
              ))}
            </TextField>

            <DateField
              date={date}
              today={today}
              onChange={setDate}
            />
          </Stack>
        }
      />

      {team.isLoading && (
        <Typography color="text.secondary">
          Loading...
        </Typography>
      )}

      {team.error && (
        <Failure error={team.error} />
      )}

      {team.data && team.data.employees.length === 0 && (
        <Typography color="text.secondary">
          No employees were employed on this date.
        </Typography>
      )}

      {team.data && team.data.employees.length > 0 && (
        <Paper sx={{ overflowX: "auto" }}>
          <Table
            size="small"
            aria-label="Team daily progress"
          >
            <TableHead>
              <TableRow>
                <TableCell>Employee</TableCell>
                <TableCell>Department</TableCell>
                <TableCell>KPI</TableCell>

                <TableCell align="right">
                  Daily target
                </TableCell>

                <TableCell align="right">
                  Daily achievement / task credit %
                </TableCell>

                <TableCell align="right">
                  MTD expected
                </TableCell>

                <TableCell align="right">
                  MTD actual / task count
                </TableCell>

                <TableCell align="right">
                  MTD %
                </TableCell>

                <TableCell>Status</TableCell>
              </TableRow>
            </TableHead>

            <TableBody>
              {team.data.employees.flatMap((row) => {
                const link = (
                  <Button
                    component={RouterLink}
                    to={`/daily-progress/team/${row.employee_id}${search}`}
                    size="small"
                  >
                    {row.full_name}
                  </Button>
                );

                // Backward-compatible: older API responses may not contain task_kpis.
                const taskKpis = row.task_kpis ?? [];

                // Show the empty state only when neither numeric nor task-credit KPIs exist.
                if (
                  row.kpis.length === 0 &&
                  taskKpis.length === 0
                ) {
                  return [
                    <TableRow key={`${row.employee_id}-none`}>
                      <TableCell>{link}</TableCell>

                      <TableCell>
                        {row.department}
                      </TableCell>

                      <TableCell colSpan={7}>
                        {row.plan_state === "ACTIVE"
                          ? `No lines with a daily figure${
                              row.unsupported_kpis
                                ? ` (${row.unsupported_kpis} without a daily formula)`
                                : ""
                            }`
                          : PLAN_STATE_LABEL[row.plan_state]}
                      </TableCell>
                    </TableRow>,
                  ];
                }

                // Existing numeric KPI rows remain unchanged.
                const numericRows = row.kpis.map((k, i) => (
                  <TableRow
                    key={`${row.employee_id}-${k.kpi_code}`}
                  >
                    <TableCell>
                      {i === 0 ? link : ""}
                    </TableCell>

                    <TableCell>
                      {i === 0 ? row.department : ""}
                    </TableCell>

                    <TableCell>
                      {k.kpi_code}
                    </TableCell>

                    <TableCell align="right">
                      {amount(k.daily_target)}
                    </TableCell>

                    <TableCell align="right">
                      {amount(k.daily_actual)}
                    </TableCell>

                    <TableCell align="right">
                      {amount(k.month_to_date_expected)}
                    </TableCell>

                    <TableCell align="right">
                      {amount(k.month_to_date_actual)}
                    </TableCell>

                    <TableCell align="right">
                      {percent(k.month_to_date_achievement_pct)}
                    </TableCell>

                    <TableCell>
                      {KPI_STATUS_LABEL[k.status] ?? k.status}
                    </TableCell>
                  </TableRow>
                ));

                // Task-credit KPI rows have no invented numeric target or actual.
                const taskRows = taskKpis.map((k, i) => (
                  <TableRow
                    key={`${row.employee_id}-${k.kpi_code}-task`}
                  >
                    <TableCell>
                      {row.kpis.length === 0 && i === 0
                        ? link
                        : ""}
                    </TableCell>

                    <TableCell>
                      {row.kpis.length === 0 && i === 0
                        ? row.department
                        : ""}
                    </TableCell>

                    <TableCell>
                      {k.kpi_code} (task credits)
                    </TableCell>

                    <TableCell align="right">
                      —
                    </TableCell>

                    <TableCell align="right">
                      {percent(k.daily_achievement_pct)}

                      <Typography
                        variant="caption"
                        display="block"
                        color="text.secondary"
                      >
                        {k.daily_task_count} tasks ·{" "}
                        {k.daily_on_time_count} on time ·{" "}
                        {k.daily_late_count} late ·{" "}
                        {k.daily_overdue_count} overdue
                      </Typography>
                    </TableCell>

                    <TableCell align="right">
                      —
                    </TableCell>

                    <TableCell align="right">
                      {k.month_to_date_task_count} tasks

                      <Typography
                        variant="caption"
                        display="block"
                        color="text.secondary"
                      >
                        {k.month_to_date_on_time_count} on time ·{" "}
                        {k.month_to_date_late_count} late ·{" "}
                        {k.month_to_date_overdue_count} overdue
                      </Typography>
                    </TableCell>

                    <TableCell align="right">
                      {percent(k.month_to_date_achievement_pct)}
                    </TableCell>

                    <TableCell>
                      {k.status === "CALCULATED"
                        ? "Calculated"
                        : k.status === "NO_APPLICABLE_TASKS"
                          ? "No applicable tasks"
                          : k.status}
                    </TableCell>
                  </TableRow>
                ));

                return [
                  ...numericRows,
                  ...taskRows,
                ];
              })}
            </TableBody>
          </Table>
        </Paper>
      )}
    </Stack>
  );
}


/* -------------------------------------------------------------------------- */
/* Individual employee daily progress (reader / read only)                   */
/* -------------------------------------------------------------------------- */

export function EmployeeDailyProgressPage() {
  const { employeeId } = useParams();

  const id = Number(employeeId);

  const [date, setDate, today] = useDay();

  const day = useEmployeeDay(id, date);

  const who = day.data?.employee;

  return (
    <Stack spacing={2}>
      <PageHeader
        eyebrow="Performance"
        title={
          who
            ? `Daily progress: ${who.full_name}`
            : "Employee daily progress"
        }
        subtitle={`${
          who ? `${who.department}. ` : ""
        }Read only, for ${formatBusinessDate(date)}.`}
        actions={
          <DateField
            date={date}
            today={today}
            onChange={setDate}
          />
        }
      />

      <Box>
        <Button
          component={RouterLink}
          to={`/daily-progress/team?date=${date}`}
          size="small"
        >
          Back to the team list
        </Button>
      </Box>

      {day.isLoading && (
        <Typography color="text.secondary">
          Loading...
        </Typography>
      )}

      {day.error && (
        <Failure error={day.error} />
      )}

      {day.data && (
        <DayView
          view={day.data}
          own={false}
        />
      )}
    </Stack>
  );
}