import {
  Alert,
  Chip,
  LinearProgress,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";

import { ApiError, api } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataBlindAcknowledgement } from "./DataBlindAcknowledgement";
import { monthName, points } from "./labels";

type ScoreState = "PROVISIONAL" | "PENDING_REVIEW" | "FINALIZED";

interface MonthlyHeadlineScore {
  id: number;
  year: number;
  month: number;
  state: ScoreState;
  scaled_total: string | null;
  band: string | null;
}

const QUERY_KEY = ["performance", "dm", "monthly-headline-scores"];

async function fetchScores(): Promise<MonthlyHeadlineScore[] | null> {
  try {
    return await api<MonthlyHeadlineScore[]>("/performance/my/kra-scores/");
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

function stateLabel(state: ScoreState): string {
  if (state === "FINALIZED") return "Finalized";
  if (state === "PROVISIONAL") return "Provisional";
  return "Under review";
}

function scoreLabel(value: string | null): string {
  return value === null ? "—" : `${points(value)} / 10`;
}

/** DM receives only the employee's own stored monthly headline score, band and state. */
export function MyDMSelfPerformance() {
  const scores = useQuery({ queryKey: QUERY_KEY, queryFn: fetchScores });

  return (
    <Stack spacing={2}>
      <Paper component="section" aria-label="My monthly KRA scores" sx={{ p: 2 }}>
        <Stack spacing={2}>
          <Typography variant="h6" component="h2">My monthly KRA performance</Typography>
          <Typography variant="body2" color="text.secondary">
            Official stored monthly headline score and band. Detailed KPI/component results and annual totals are not shown here.
          </Typography>

          {scores.isPending && <LinearProgress aria-label="Loading monthly KRA scores" />}
          {scores.isError && <ApiErrorAlert error={scores.error} />}
          {scores.data === null && (
            <Alert severity="info">
              No employee record is linked to this login, so there are no monthly KRA scores to show.
            </Alert>
          )}
          {scores.data && scores.data.length === 0 && (
            <Alert severity="info">No monthly KRA scores yet.</Alert>
          )}
          {scores.data && scores.data.length > 0 && (
            <Table size="small" aria-label="Monthly KRA headline scores">
              <TableHead>
                <TableRow>
                  <TableCell>Month</TableCell>
                  <TableCell>Status</TableCell>
                  <TableCell>Score</TableCell>
                  <TableCell>Band</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {scores.data.map((row) => (
                  <TableRow key={row.id}>
                    <TableCell>{monthName(row.month)} {row.year}</TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={stateLabel(row.state)}
                        color={row.state === "FINALIZED" ? "success" : "default"}
                        variant="outlined"
                      />
                    </TableCell>
                    <TableCell>{scoreLabel(row.scaled_total)}</TableCell>
                    <TableCell>{row.band || "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Stack>
      </Paper>

      <DataBlindAcknowledgement headlineScoreVisible />
    </Stack>
  );
}
