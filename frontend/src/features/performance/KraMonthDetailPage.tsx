/** One KRA month for HR / Admin with the monthly review workflow (Phase 7.3 API):
 * calculate / recalculate, HR scores and N/A for manual components, generation-gap decisions,
 * submit, KPI adjustments, deductions and reversals, return for recalculation, finalize and an
 * authorized reopen. Buttons appear only for the permissions the signed-in user holds and the
 * states the backend accepts; the backend still checks everything (it also refuses any action on
 * the reviewer's own month). All figures are the stored values the API returns. */
import {
  Alert, Box, Button, Chip, LinearProgress, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography,
} from "@mui/material";
import { Fragment, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { PERM, type KraReviewMonth } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useKraCalculate, useKraMonth } from "./api";
import { STATUS_LABEL, SCOPE_LABEL, monthName, naReasonLabel, points, weightPoints } from "./labels";
import { ReviewActionDialog, type ReviewAction } from "./ReviewActionDialog";
import { GovernancePanel } from "./GovernancePanel";
import { MeasuredCell } from "./MeasuredCell";
import { ReviewLogPanel } from "./ReviewLogPanel";

export function KraMonthDetailPage() {
  const navigate = useNavigate();
  const id = Number(useParams().id);
  const month = useKraMonth(id);
  if (!Number.isInteger(id) || id <= 0) return <Alert severity="error">This KRA month does not exist.</Alert>;
  if (month.isPending) return <LinearProgress aria-label="Loading the KRA month" />;
  if (month.isError) {
    return (
      <Stack spacing={1}>
        <Box><Button onClick={() => navigate("/performance/months")}>Back to KRA months</Button></Box>
        <ApiErrorAlert error={month.error} />
      </Stack>
    );
  }
  return <MonthReview month={month.data} refreshing={month.isFetching} />;
}

function MonthReview({ month: m, refreshing }: { month: KraReviewMonth; refreshing: boolean }) {
  const navigate = useNavigate();
  const { hasPerm } = useAuth();
  const [action, setAction] = useState<ReviewAction | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const calculate = useKraCalculate();

  const own = m.is_own_month === true;
  // D-03: an HR employee's month is reviewed only by a holder of performance.review_hr_performance (HR). The server refuses (403) and audits
  // anyone else; this only stops offering actions that would be refused (N1, 27 Oct 2026).
  const bossOnly = m.requires_boss_authority === true && !hasPerm(PERM.reviewHrPerformance);
  const blocked = own || bossOnly;
  const canManage = hasPerm(PERM.managePerformance) && !blocked;
  const canFinalize = hasPerm(PERM.finalizePerformance) && !blocked;
  const canReopen = hasPerm(PERM.reopenPerformance) && !blocked;
  const calculated = m.status === "CALCULATED";
  const underReview = m.status === "UNDER_REVIEW";
  const finalized = m.status === "FINALIZED";
  const hrInput = canManage && (calculated || underReview);
  const reviewInput = canManage && underReview;
  const title = `${monthName(m.month)} ${m.year}`;
  const open = (next: ReviewAction) => { setNotice(null); calculate.reset(); setAction(next); };
  const recalculate = () => {
    setNotice(null);
    calculate.mutate({ employee: m.employee, year: m.year, month: m.month }, {
      onSuccess: () => setNotice("Recalculate: saved."),
    });
  };
  const cap = m.deduction_cap;

  return (
    <Stack spacing={2}>
      <Box>
        <Button onClick={() => navigate("/performance/months")}>Back to KRA months</Button>
        <Typography variant="h2" component="h1">KRA month · {title}</Typography>
        <Typography color="text.secondary">
          {m.employee_name ? `${m.employee_name} · ` : ""}
          {STATUS_LABEL[m.status] ?? m.status}{m.provisional ? " (provisional)" : ""} · reopened {m.reopen_count} time(s)
          {m.finalized_at && <> · finalized <DateTimeText value={m.finalized_at} /></>}
        </Typography>
      </Box>
      {refreshing && <LinearProgress aria-label="Refreshing" />}
      {own && (
        <Alert severity="info">
          This is your own KRA month. You cannot calculate, score, adjust, deduct, submit, finalize or reopen it;
          another authorized reviewer must do that.
        </Alert>
      )}
      {!own && bossOnly && (
        <Alert severity="info">
          This is an HR employee&apos;s KRA month. Only HR can calculate, score, adjust, deduct, submit, finalize or reopen it.
        </Alert>
      )}
      {notice && <Alert severity="success" role="status" onClose={() => setNotice(null)}>{notice}</Alert>}
      {calculate.isError && <ApiErrorAlert error={calculate.error} />}

      <Paper sx={{ p: 2 }} aria-label="Totals">
        <Stack direction="row" spacing={3} sx={{ alignItems: "baseline", flexWrap: "wrap" }}>
          <Typography variant="h4" component="p" aria-label="Score out of 10">
            {m.scaled_total === null || m.scaled_total === undefined ? "—" : points(m.scaled_total)}
            <Typography component="span" color="text.secondary"> / 10</Typography>
          </Typography>
          <Typography>Band <strong>{m.band || "—"}</strong>{m.band_ceiling ? ` (ceiling: ${m.band_ceiling})` : ""}</Typography>
        </Stack>
        <Typography>
          Final <strong>{points(m.final_total)}</strong> of {points(m.max_points_applicable)} applicable points · automatic {points(m.auto_total)}
          {" "}· adjustments {points(m.adjustment_total)} · deductions {points(m.deduction_total)}
        </Typography>
        {(m.scaled_total === null || m.scaled_total === undefined) && m.max_points_applicable !== null && (
          <Typography color="text.secondary">Nothing is applicable this month, so there is no score and no band.</Typography>
        )}
        {cap && (
          <Typography variant="body2" color={cap.applied ? "warning.main" : "text.secondary"}>
            {cap.in_force === false
              ? `Finalized before the 50% month deduction cap existed: shown exactly as stored (${points(cap.eligible_points)} points deducted). Reopening it applies the cap to its stored figures.`
              : cap.applied
              ? `Month deduction cap applied: deductions of ${points(cap.eligible_points)} points were reduced pro rata to the ${points(cap.limit_pct)}% limit of ${points(cap.limit_points)} points.`
              : `Deduction cap: at most ${points(cap.limit_pct)}% (${points(cap.limit_points)} of ${points(cap.base_points)} points) can be deducted this month.`}
          </Typography>
        )}
      </Paper>

      {!blocked && (
        <Stack direction="row" spacing={1} component="section" aria-label="Review actions" sx={{ flexWrap: "wrap", rowGap: 1, alignItems: "center" }}>
          {canManage && calculated && (
            <Button variant="outlined" onClick={recalculate} disabled={calculate.isPending}>
              {calculate.isPending ? "Recalculating…" : "Recalculate"}
            </Button>
          )}
          {canManage && calculated && (
            <Button variant="contained" disabled={m.provisional} onClick={() => open({ type: "submit" })}>Submit for review</Button>
          )}
          {reviewInput && <Button variant="outlined" onClick={() => open({ type: "deduct" })}>Apply deduction</Button>}
          {reviewInput && <Button variant="outlined" onClick={() => open({ type: "return" })}>Return for recalculation</Button>}
          {canFinalize && underReview && (
            <Button variant="contained" disabled={m.blockers.length > 0} onClick={() => open({ type: "finalize" })}>Finalize</Button>
          )}
          {canReopen && finalized && <Button variant="outlined" onClick={() => open({ type: "reopen" })}>Reopen</Button>}
          {canManage && calculated && m.provisional && (
            <Typography variant="body2" color="text.secondary">The month is still running; recalculate it after month end, then submit it.</Typography>
          )}
          {canFinalize && underReview && m.blockers.length > 0 && (
            <Typography variant="body2" color="text.secondary">Resolve the open items below before finalizing.</Typography>
          )}
        </Stack>
      )}

      {m.blockers.length > 0 && (
        <Alert severity="warning" aria-label="Open before finalizing">
          <Typography variant="subtitle2">Open before finalizing</Typography>
          <Stack spacing={0.5}>
            {m.blockers.map((b, index) => (
              <Stack key={index} direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                <Typography variant="body2">{b.message}</Typography>
                {hrInput && b.kind === "UNDECIDED_GAP" && b.occurrence_id !== undefined && (
                  <Button size="small" onClick={() => open({ type: "gap", blocker: b })}>Decide</Button>
                )}
              </Stack>
            ))}
          </Stack>
        </Alert>
      )}

      <GovernancePanel monthId={m.id} />

      {m.status === "FINALIZED" && (
        <Typography variant="body2" color="text.secondary" aria-label="Employee acknowledgement">
          {m.current_acknowledged_at
            ? <>Acknowledged by the employee on <DateTimeText value={m.current_acknowledged_at} />.</>
            : "Not yet acknowledged by the employee for this finalization."}
          {(m.acknowledgements ?? []).filter((a) => a.finalization_round !== m.reopen_count).map((a) => (
            <Fragment key={a.finalization_round}>
              {" "}Earlier finalization {a.finalization_round + 1} acknowledged on <DateTimeText value={a.acknowledged_at} /> (final {points(a.final_total)}{a.band ? `, band ${a.band}` : ""}).
            </Fragment>
          ))}
        </Typography>
      )}

      <KpiTable month={m} hrInput={hrInput} reviewInput={reviewInput} onAction={open} />
      <Deductions month={m} canReverse={reviewInput} onAction={open} />
      <ReviewLogPanel monthId={m.id} employeeId={m.employee} employeeName={m.employee_name} canWrite={canManage} />

      <ReviewActionDialog month={m} action={action} onClose={() => setAction(null)}
        onDone={(message) => { setAction(null); setNotice(message); }} />
    </Stack>
  );
}

function KpiTable({ month: m, hrInput, reviewInput, onAction }: {
  month: KraReviewMonth; hrInput: boolean; reviewInput: boolean; onAction: (a: ReviewAction) => void;
}) {
  return (
    <Paper>
      <Table size="small" aria-label="KPI points">
        <TableHead>
          <TableRow>
            <TableCell>KPI / component</TableCell><TableCell>Actual vs target</TableCell><TableCell>Max</TableCell><TableCell>Achievement</TableCell>
            <TableCell>Automatic</TableCell><TableCell>Adjustment</TableCell><TableCell>Deduction</TableCell>
            <TableCell>Final</TableCell><TableCell>Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {m.kpis.map((k) => (
            <Fragment key={k.kpi_id}>
              <TableRow>
                <TableCell>
                  <strong>{k.name}</strong>
                  {k.not_applicable && <Chip size="small" sx={{ ml: 1 }} label={`N/A · ${naReasonLabel(k.na_reason)}`} />}
                  {!k.not_applicable && k.hr_marked_na && <Chip size="small" sx={{ ml: 1 }} variant="outlined" label="Part marked N/A by HR" />}
                </TableCell>
                <TableCell><MeasuredCell row={k} /></TableCell>
                <TableCell>{weightPoints(k.weight)}</TableCell>
                <TableCell>{k.achievement_pct ? `${points(k.achievement_pct)}%` : "—"}</TableCell>
                <TableCell>{points(k.auto_points)}</TableCell>
                <TableCell>{points(k.adjustment_points)}</TableCell>
                <TableCell>{points(k.deduction_points)}</TableCell>
                <TableCell>{k.not_applicable ? "N/A" : points(k.final_points)}</TableCell>
                <TableCell>
                  {reviewInput && !k.not_applicable && (
                    <Button size="small" onClick={() => onAction({ type: "adjust", kpi: k })} aria-label={`Adjust ${k.name}`}>Adjust</Button>
                  )}
                </TableCell>
              </TableRow>
              {(k.components ?? []).map((c) => {
                const manual = c.source_type === "MANUAL_ENTRY";
                return (
                  <TableRow key={`c-${c.component_id}`}>
                    <TableCell sx={{ pl: 4 }}>
                      {c.label}{manual ? " (HR score)" : ""}
                      {c.hr_reason && <Typography variant="body2" color="text.secondary">HR reason: {c.hr_reason}</Typography>}
                    </TableCell>
                    <TableCell />
                    <TableCell />
                    <TableCell colSpan={2}>
                      {!c.applicable ? `N/A · ${naReasonLabel(c.na_reason)}`
                        : manual ? (c.manual_achievement_pct === null ? "Awaiting HR score" : `${points(c.manual_achievement_pct)}%`)
                          : `${c.achievement_pct === null ? "—" : `${points(c.achievement_pct)}%`} · on time ${c.on_time_count}, late ${c.late_count}, overdue ${c.overdue_count}${c.excluded_count ? `, excluded ${c.excluded_count}` : ""}`}
                    </TableCell>
                    <TableCell />
                    <TableCell>{Number(c.deduction_points) ? points(c.deduction_points) : ""}</TableCell>
                    <TableCell />
                    <TableCell>
                      {hrInput && manual && (
                        <Stack direction="row" spacing={0.5}>
                          <Button size="small" onClick={() => onAction({ type: "manual", kpi: k, component: c })}
                            aria-label={`Enter score for ${c.label}`}>Score</Button>
                          {c.na_reason !== "HR_MARKED_NA" && (
                            <Button size="small" onClick={() => onAction({ type: "na", kpi: k, component: c })}
                              aria-label={`Mark ${c.label} not applicable`}>Mark N/A</Button>
                          )}
                        </Stack>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
              {(k.adjustments ?? []).map((a) => (
                <TableRow key={`a-${a.id}`}>
                  <TableCell sx={{ pl: 4 }} colSpan={9}>
                    <Typography variant="body2" color="text.secondary">
                      Adjustment {points(a.before_points)} → {points(a.after_points)} ({a.reason}) · <DateTimeText value={a.created_at} />
                      {k.latest_adjustment_id === a.id ? (k.adjustment_applied ? " · counts" : " · not applied (KPI now not applicable or out of range)") : " · replaced"}
                    </Typography>
                  </TableCell>
                </TableRow>
              ))}
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </Paper>
  );
}

function Deductions({ month: m, canReverse, onAction }: {
  month: KraReviewMonth; canReverse: boolean; onAction: (a: ReviewAction) => void;
}) {
  const kpiName = (id: number | null) => m.kpis.find((k) => k.kpi_id === id)?.name ?? "";
  return (
    <>
      <Typography variant="h6" component="h2">Deduction records</Typography>
      {m.deduction_applications.length === 0 ? (
        <Typography color="text.secondary">No deductions recorded.</Typography>
      ) : (
        <Table size="small" aria-label="Deduction records">
          <TableHead>
            <TableRow>
              <TableCell>Rule</TableCell><TableCell>Scope</TableCell><TableCell>Percentage / ceiling</TableCell>
              <TableCell>Evidence</TableCell><TableCell>Reason</TableCell><TableCell>Status</TableCell><TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {m.deduction_applications.map((a) => (
              <TableRow key={a.id}>
                <TableCell>{a.rule_name}</TableCell>
                <TableCell>{SCOPE_LABEL[a.scope] ?? a.scope}{a.kpi_id ? ` · ${kpiName(a.kpi_id)}` : ""}</TableCell>
                <TableCell>{a.percent ? `${points(a.percent)}%` : a.ceiling_band || "—"}</TableCell>
                <TableCell>{a.evidence || "—"}</TableCell>
                <TableCell>{a.reason}</TableCell>
                <TableCell>{a.reverses ? "Reversal" : a.reversed_by ? "Reversed" : a.active ? "Active" : "Not counted"}</TableCell>
                <TableCell>
                  {canReverse && !a.reverses && !a.reversed_by && (
                    <Button size="small" onClick={() => onAction({ type: "reverse", application: a })}
                      aria-label={`Reverse ${a.rule_name}`}>Reverse</Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {m.deduction_lines.length > 0 && (
        <Table size="small" aria-label="Points taken per rule">
          <TableHead>
            <TableRow><TableCell>Rule</TableCell><TableCell>Applies to</TableCell><TableCell>Before cap</TableCell><TableCell>Points</TableCell><TableCell>Counted</TableCell></TableRow>
          </TableHead>
          <TableBody>
            {m.deduction_lines.map((line, index) => (
              <TableRow key={index}>
                <TableCell>{line.rule_name}</TableCell>
                <TableCell>{[line.kpi, line.component].filter(Boolean).join(" · ") || "Whole month"}</TableCell>
                <TableCell>{line.ceiling_band ? "" : points(line.eligible_points ?? null)}</TableCell>
                <TableCell>{line.ceiling_band ? `Band ceiling: ${line.ceiling_band}` : points(line.points)}</TableCell>
                <TableCell>{line.effective ? "Yes" : "No"}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </>
  );
}
