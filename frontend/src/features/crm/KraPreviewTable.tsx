/** Live KRA preview (29 Oct 2026): each KPI's measured actual next to its effective target,
 * achievement, benchmark score and points - all computed by the backend KRA engine; the browser
 * only formats them. Never presented as the official score. */
import { Alert, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from "@mui/material";
import { Link as RouterLink } from "react-router-dom";

import type { KraPreview, KraPreviewLine, KraPreviewLineStatus } from "../../api/types";
import { formatValue, METRIC_NAME } from "./rmDaily";

type ChipColor = "default" | "success" | "info" | "warning" | "error";
export const PREVIEW_STATUS: Record<KraPreviewLineStatus, { label: string; color: ChipColor }> = {
  SCORED: { label: "Scored (preview)", color: "info" },
  NOT_APPLICABLE: { label: "Not applicable", color: "default" },
  TARGET_AWAITING_APPROVAL: { label: "Target awaiting approval · score pending", color: "warning" },
  TARGET_MISSING: { label: "No target · score pending", color: "warning" },
  PLAN_NOT_RESOLVED: { label: "Plan not in force · score pending", color: "default" },
};
const BASIS: Record<string, string> = { PER_MONTH: "per month", PER_WORKING_DAY: "per working day" };
const DIRECTION: Record<string, string> = { HIGHER: "higher is better", LOWER: "lower is better" };
const PLAN_STATE: Record<string, string> = {
  NO_PLAN: "No KRA plan applies to you for this month",
  AMBIGUOUS_ROLE: "More than one plan could apply; HR must set your plan",
};

function TargetCell({ line }: { line: KraPreviewLine }) {
  const unit = line.unit ?? line.metric_unit ?? "";
  const t = line.target;
  if (t.placeholder) return <Typography variant="body2" color="warning.main">Target awaiting approval</Typography>;
  if (t.value === null) return <Typography variant="body2" color="text.secondary">—</Typography>;
  const perDay = line.basis === "PER_WORKING_DAY";
  return (
    <Stack spacing={0}>
      <Typography variant="body2">{formatValue(perDay ? t.effective : t.value, unit)}</Typography>
      <Typography variant="caption" color="text.secondary">
        {perDay
          ? `${formatValue(t.value, unit)} ${BASIS.PER_WORKING_DAY} × ${t.eligible_working_days ?? "—"} working days`
          : BASIS[line.basis ?? ""] ?? ""}
        {t.state === "OVERRIDE" ? " · your own target" : t.state === "REFERENCE_ONLY" ? " · plan not in force" : ""}
      </Typography>
    </Stack>
  );
}

export function KraPreviewTable({ preview, name, naLabels = {} }: { preview: KraPreview; name: string; naLabels?: Record<string, string> }) {
  const plan = preview.plan;
  const total = preview.total;
  const resolved = plan?.state === "RESOLVED";
  return (
    <Stack spacing={1} component="section" aria-label={`${name} KRA live preview`}>
      <Alert severity="info" icon={false}>
        <strong>Live preview — not the official KRA score.</strong> {preview.note}
      </Alert>
      {plan && !resolved && (
        <Alert severity="warning">
          {PLAN_STATE[plan.state] ?? "No KRA plan applies"}: {plan.reason}
          {plan.reference && ` Targets shown for reference come from ${plan.reference.configuration} v${plan.reference.version} (${plan.reference.status}, from ${plan.reference.effective_from}); nothing is scored.`}
        </Alert>
      )}
      <Table size="small" aria-label={`${name} actual versus target`}>
        <TableHead><TableRow>
          <TableCell>KPI</TableCell><TableCell>Measured actual</TableCell><TableCell>Target</TableCell>
          <TableCell>Achievement</TableCell><TableCell>Score</TableCell><TableCell>Points</TableCell><TableCell>Status</TableCell>
        </TableRow></TableHead>
        <TableBody>{preview.lines.map((line) => {
          const unit = line.unit ?? line.metric_unit ?? "";
          const s = PREVIEW_STATUS[line.status];
          return (
            <TableRow key={line.metric_code}>
              <TableCell>
                <Tooltip title={line.label}><span>{METRIC_NAME[line.metric_code] ?? line.label}</span></Tooltip>
                {line.direction && <Typography variant="caption" color="text.secondary" component="div">{DIRECTION[line.direction]}</Typography>}
                {line.metric_code === "RM_R13" && (
                  <Typography variant="caption" component="div"><RouterLink to="/clients/review-schedule">See which clients are due for a review</RouterLink></Typography>
                )}
              </TableCell>
              <TableCell>{line.actual === null ? (naLabels[line.na_reason] ?? (line.na_reason || "—")) : formatValue(line.actual, unit)}</TableCell>
              <TableCell><TargetCell line={line} /></TableCell>
              <TableCell>{line.achievement_pct === null ? "—" : `${formatValue(line.achievement_pct, "COUNT")}%`}</TableCell>
              <TableCell>{line.score_pct === null ? "—" : `${formatValue(line.score_pct, "COUNT")}%`}</TableCell>
              <TableCell>{line.points === null ? "—" : `${Number(line.points).toFixed(2)} / ${line.weight}`}</TableCell>
              <TableCell>
                <Tooltip title={line.status_reason || line.na_reason || ""}>
                  <Chip size="small" label={s.label} color={s.color} variant={s.color === "default" ? "outlined" : "filled"} />
                </Tooltip>
                {line.pending_cases ? <Typography variant="caption" component="div">{line.pending_cases} case(s) still open</Typography> : null}
              </TableCell>
            </TableRow>
          );
        })}</TableBody>
      </Table>
      <Typography variant="body2" aria-label={`${name} preview total`}>
        {total.state === "PREVIEW"
          ? `Preview total: ${Number(total.points_before_deductions).toFixed(2)} of ${total.applicable_max} applicable points (${Number(total.scaled_before_deductions).toFixed(2)} / 10${total.band ? `, ${total.band}` : ""}). ${total.reason}`
          : total.state === "SCORE_PENDING" ? `Score pending. ${total.reason}` : `No preview score. ${total.reason}`}
      </Typography>
    </Stack>
  );
}
