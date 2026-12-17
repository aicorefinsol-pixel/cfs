/** 29 Oct 2026: the STORED actual next to the stored effective target of a measured KPI, with
 * unit, direction and basis, as the monthly calculation recorded them (never recomputed here). */
import { Stack, Typography } from "@mui/material";

import type { KraMeasuredFields } from "../../api/types";
import { formatValue } from "../crm/rmDaily";

const BASIS: Record<string, string> = { PER_MONTH: "per month", PER_WORKING_DAY: "per working day" };

export function MeasuredCell({ row }: { row: KraMeasuredFields }) {
  if ((row.actual_value ?? null) === null && (row.target_value ?? null) === null) return <>—</>;
  const unit = row.unit ?? "";
  const notes = [
    row.target_basis === "PER_WORKING_DAY" && row.eligible_working_days !== null && row.eligible_working_days !== undefined
      ? `${BASIS.PER_WORKING_DAY} × ${row.eligible_working_days} working days` : BASIS[row.target_basis ?? ""],
    row.direction === "LOWER" ? "lower is better" : undefined,
    row.target_source === "OVERRIDE" ? "employee's own target" : undefined,
  ].filter(Boolean);
  return (
    <Stack spacing={0}>
      <Typography variant="body2">{formatValue(row.actual_value ?? null, unit)} of {formatValue(row.target_value ?? null, unit)}</Typography>
      {notes.length > 0 && <Typography variant="caption" color="text.secondary">{notes.join(" · ")}</Typography>}
    </Stack>
  );
}
