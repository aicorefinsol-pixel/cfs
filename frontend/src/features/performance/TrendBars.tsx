import { Box, Paper, Stack, Typography } from "@mui/material";

import type { KraMyMonthRow } from "../../api/types";
import { KRA_SCALE, monthName, monthShort, points } from "./labels";

const CHART_HEIGHT = 140;

/** The month's score on the 10-point scale: the backend's scaled total (N/A KPIs left out of the
 * maximum). null = nothing applicable (no score). An older response without the field falls
 * back to the stored final total. */
function score(row: KraMyMonthRow): string | null {
  return row.scaled_total !== undefined ? row.scaled_total : row.final_total;
}

function describe(month: number, row: KraMyMonthRow | undefined): string {
  if (!row) return `${monthName(month)}: no result`;
  if (row.state === "PENDING_REVIEW") return `${monthName(month)}: under review, score pending`;
  const kind = row.state === "PROVISIONAL" ? "provisional" : "finalized";
  if (row.final_total !== null && score(row) === null) return `${monthName(month)}: nothing applicable, ${kind}`;
  return `${monthName(month)}: ${points(score(row))} of ${KRA_SCALE}, ${kind}`;
}

/** Monthly trend of one calendar year on the fixed 10-point scale, drawn with MUI boxes (no
 * chart library): finalized months solid, the provisional month outlined, months under review
 * labelled "Pending", months without a result left empty (never drawn as 0). */
export function TrendBars({ year, months }: { year: number; months: KraMyMonthRow[] }) {
  const byMonth = new Map(months.filter((m) => m.year === year).map((m) => [m.month, m]));
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h6" component="h3" sx={{ mb: 1 }}>Monthly trend {year}</Typography>
      <Stack direction="row" spacing={1} role="list" aria-label={`Monthly trend ${year}`}
        sx={{ alignItems: "flex-end", overflowX: "auto" }}>
        {Array.from({ length: 12 }, (_, index) => index + 1).map((month) => {
          const row = byMonth.get(month);
          const value10 = row && row.state !== "PENDING_REVIEW" && row.final_total !== null ? score(row) : null;
          const shown = !!row && value10 !== null;
          const value = shown ? Math.max(0, Math.min(KRA_SCALE, Number(value10))) : 0;
          const height = Math.round((value / KRA_SCALE) * CHART_HEIGHT);
          return (
            <Stack key={month} role="listitem" aria-label={describe(month, row)}
              sx={{ alignItems: "center", minWidth: 36, flex: 1 }}>
              <Typography variant="caption" sx={{ minHeight: 18 }}>
                {shown ? points(value10) : !row ? "" : row.state === "PENDING_REVIEW" ? "Pending" : "N/A"}
              </Typography>
              <Box sx={{ height: CHART_HEIGHT, display: "flex", alignItems: "flex-end", width: "100%" }}>
                {shown && row && (
                  <Box data-testid={`bar-${month}`} data-state={row.state}
                    sx={{
                      width: "100%", height, borderRadius: "4px 4px 0 0",
                      bgcolor: row.state === "FINALIZED" ? "primary.main" : "transparent",
                      border: row.state === "PROVISIONAL" ? "2px dashed" : "none",
                      borderColor: "primary.main",
                    }} />
                )}
              </Box>
              <Typography variant="caption" color="text.secondary">{monthShort(month)}</Typography>
            </Stack>
          );
        })}
      </Stack>
      <Typography variant="caption" color="text.secondary">
        Solid: finalized. Dashed: provisional (month in progress). Scale: 0–{KRA_SCALE} points.
      </Typography>
    </Paper>
  );
}
