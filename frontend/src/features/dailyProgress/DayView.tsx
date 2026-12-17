/** One employee's day, as the API computed it. Used by "My daily progress" (remarks allowed) and by the
 * reader's employee page (read only). LIVE figures and the CLOSED snapshot are always separate panels,
 * each labelled, so a closed record is never read as live and live is never read as closed. */
import {
  Alert, Box, Button, Chip, List, ListItem, ListItemText, Paper, Stack, Table, TableBody, TableCell, TableHead,
  TableRow, TextField, Typography,
} from "@mui/material";
import { useState } from "react";

import type {
  DailyClosedKpi, DailyClosedSnapshot, DailyKpiLine, DailyProgressView, DailyRemarkVersion, DailySnapshotRevision, DailyUnsupportedLine,
} from "../../api/types";
import { DateTimeText } from "../../components/DateTimeText";
import { remarkErrorMessage, useSaveRemark } from "./api";
import {
  amount, dayExplanation, differenceFieldLabel, differenceValue, KPI_STATUS_EXPLANATION, KPI_STATUS_LABEL,
  leaveFactText, percent, PLAN_STATE_LABEL, plainNumber, UNSUPPORTED_REASON_LABEL,
} from "./labels";

function RemarkHistory({ line, history }: { line: DailyKpiLine | DailyUnsupportedLine; history: DailyRemarkVersion[] }) {
  const mine = history.filter((h) => h.kpi_id === line.kpi_id);
  return (
    <Box sx={{ mt: 1 }}>
      <Typography variant="subtitle2" component="h4">Remark history</Typography>
      {mine.length === 0 ? (
        <Typography variant="body2" color="text.secondary">No remark history for this day.</Typography>
      ) : (
        <List dense disablePadding aria-label={`Remark history for ${line.kpi_name}`}>
          {mine.map((h) => (
            <ListItem key={h.version} disableGutters>
              <ListItemText
                primary={`Version ${h.version}: ${h.remark}`}
                secondary={<>Saved <DateTimeText value={h.saved_at} />{h.previous_remark !== null ? ` - replaced: ${h.previous_remark}` : ""}</>}
              />
            </ListItem>
          ))}
        </List>
      )}
    </Box>
  );
}

function RemarkBox({ line, date, own, locked }: { line: DailyKpiLine | DailyUnsupportedLine; date: string; own: boolean; locked: boolean }) {
  const save = useSaveRemark(date);
  const saved = line.remark;
  const [text, setText] = useState(saved?.text ?? "");
  // A new saved version (after a save or a reload) replaces the box with what the server holds now.
  const [seen, setSeen] = useState(saved?.version ?? 0);
  if ((saved?.version ?? 0) !== seen) {
    setSeen(saved?.version ?? 0);
    setText(saved?.text ?? "");
  }
  const editable = own && line.can_remark;
  if (!editable) {
    return (
      <Box>
        <Typography variant="subtitle2" component="h4">Remark</Typography>
        {saved ? <Typography>{saved.text}</Typography> : <Typography color="text.secondary">No remark for this day.</Typography>}
        {own && locked && <Typography variant="caption" color="text.secondary">This month's KRA is finalized: remarks are locked.</Typography>}
        {save.error && <Alert severity="error" role="alert" sx={{ mt: 1 }}>{remarkErrorMessage(save.error)}</Alert>}
      </Box>
    );
  }
  const label = `Remark for ${line.kpi_name}`;
  const unchanged = text.trim() === (saved?.text ?? "") || text.trim() === "";
  return (
    <Stack spacing={1}>
      <TextField
        label={label} value={text} multiline minRows={2} onChange={(e) => setText(e.target.value)}
        inputProps={{ maxLength: 2000 }} helperText={saved ? `Saved remark, version ${saved.version}` : "No remark yet"}
      />
      {save.error && <Alert severity="error" role="alert">{remarkErrorMessage(save.error)}</Alert>}
      <Box>
        <Button
          variant="outlined" size="small" disabled={save.isPending || unchanged} aria-label={`Save remark for ${line.kpi_name}`}
          onClick={() => save.mutate({ date, kpi: line.kpi_id, remark: text, version: saved?.version ?? null })}
        >
          Save remark
        </Button>
      </Box>
    </Stack>
  );
}

function FigureRow({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <TableRow>
      <TableCell component="th" scope="row">{label}</TableCell>
      <TableCell align="right" sx={strong ? { fontWeight: 600 } : undefined}>{value}</TableCell>
    </TableRow>
  );
}

function KpiCard({ line, date, own, locked, history }: { line: DailyKpiLine; date: string; own: boolean; locked: boolean; history: DailyRemarkVersion[] }) {
  const na = line.status === "NO_ELIGIBLE_UNITS";
  const showFigures = (line.status === "OK" || line.status === "ACTUAL_NOT_AVAILABLE" || na) && line.daily && line.month_to_date;
  const d = line.daily;
  const m = line.month_to_date;
  const u = line.unit;
  return (
    <Paper component="section" aria-label={`KPI ${line.kpi_name}`} sx={{ p: 2 }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <Typography variant="h3" component="h3" sx={{ fontSize: "1.1rem" }}>{line.kpi_name}</Typography>
        <Chip size="small" label={KPI_STATUS_LABEL[line.status]} color={line.status === "OK" ? "success" : na ? "default" : "warning"} />
        <Chip size="small" variant="outlined" label="Live" />
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        Monthly target {amount(line.target.monthly_target, u)}
        {line.target.source ? ` (${line.target.source === "OVERRIDE" ? "approved employee target" : "KRA plan"})` : ""}
        {line.total_eligible_units ? `; ${plainNumber(line.total_eligible_units)} eligible days in the month` : ""}
        {line.daily_unit_target ? `; ${amount(line.daily_unit_target, u)} per eligible day` : ""}
      </Typography>
      {KPI_STATUS_EXPLANATION[line.status] && (
        <Alert severity={na ? "info" : "warning"} sx={{ mb: 1 }}>{KPI_STATUS_EXPLANATION[line.status]}</Alert>
      )}
      {line.target.note && <Typography variant="caption" color="text.secondary" component="p">{line.target.note}</Typography>}
      {showFigures && d && m && (
        <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" }, gap: 2, mb: 2 }}>
          <Table size="small" aria-label={`Day figures for ${line.kpi_name}`}>
            <TableHead><TableRow><TableCell colSpan={2}>This day</TableCell></TableRow></TableHead>
            <TableBody>
              <FigureRow label="Daily target" value={amount(d.target, u)} />
              <FigureRow label="Daily achievement" value={amount(d.actual, u)} strong />
              <FigureRow label="Daily achievement %" value={percent(d.achievement_pct)} />
              <FigureRow label="Daily variance (actual - target)" value={amount(d.variance, u)} />
            </TableBody>
          </Table>
          <Table size="small" aria-label={`Month to date figures for ${line.kpi_name}`}>
            <TableHead><TableRow><TableCell colSpan={2}>Month to date</TableCell></TableRow></TableHead>
            <TableBody>
              <FigureRow label="Month-to-date expected" value={amount(m.expected, u)} />
              <FigureRow label="Month-to-date actual" value={amount(m.actual, u)} strong />
              <FigureRow label="Month-to-date achievement %" value={percent(m.achievement_pct)} />
              <FigureRow label="Month-to-date variance (actual - expected)" value={amount(m.variance, u)} />
            </TableBody>
          </Table>
        </Box>
      )}
      <RemarkBox line={line} date={date} own={own} locked={locked} />
      <RemarkHistory line={line} history={history} />
    </Paper>
  );
}

function UnsupportedCard({ line, date, own, locked, history }: { line: DailyUnsupportedLine; date: string; own: boolean; locked: boolean; history: DailyRemarkVersion[] }) {
  return (
    <Paper component="section" aria-label={`Unsupported KPI ${line.kpi_name}`} sx={{ p: 2 }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <Typography variant="h3" component="h3" sx={{ fontSize: "1.1rem" }}>{line.kpi_name}</Typography>
        <Chip size="small" label="No daily figure" />
      </Stack>
      <Typography sx={{ mb: 0.5 }}>{UNSUPPORTED_REASON_LABEL[line.reason_code] ?? "This line has no daily formula."}</Typography>
      {line.reason && <Typography variant="caption" color="text.secondary" component="p" sx={{ mb: 1 }}>System note: {line.reason}</Typography>}
      <RemarkBox line={line} date={date} own={own} locked={locked} />
      <RemarkHistory line={line} history={history} />
    </Paper>
  );
}

function ClosedKpiTable({ kpis, view }: { kpis: DailyClosedKpi[]; view: DailyProgressView }) {
  const meta = new Map(view.kpis.map((k) => [k.kpi_code, k]));
  return (
    <Table size="small" aria-label="Closed snapshot figures">
      <TableHead>
        <TableRow>
          <TableCell>KPI</TableCell><TableCell align="right">Closed daily target</TableCell><TableCell align="right">Closed daily actual</TableCell>
          <TableCell align="right">Closed month-to-date expected</TableCell><TableCell align="right">Closed month-to-date actual</TableCell>
          <TableCell align="right">Closed month-to-date %</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {kpis.map((k) => {
          const live = meta.get(k.kpi_code);
          const unit = live?.unit;
          return (
            <TableRow key={k.kpi_code}>
              <TableCell>{live?.kpi_name ?? k.kpi_code}{k.status !== "OK" ? ` (${KPI_STATUS_LABEL[k.status] ?? k.status})` : ""}</TableCell>
              <TableCell align="right">{amount(k.daily?.target, unit)}</TableCell>
              <TableCell align="right">{amount(k.daily?.actual, unit)}</TableCell>
              <TableCell align="right">{amount(k.month_to_date?.expected, unit)}</TableCell>
              <TableCell align="right">{amount(k.month_to_date?.actual, unit)}</TableCell>
              <TableCell align="right">{percent(k.month_to_date?.achievement_pct)}</TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

function SnapshotHistory({ history }: { history: DailySnapshotRevision[] }) {
  if (history.length === 0) return null;
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="h3" component="h3" sx={{ fontSize: "1.05rem" }}>Closed snapshot history</Typography>
      <List dense aria-label="Closed snapshot history">
        {history.map((r) => (
          <ListItem key={r.revision} disableGutters>
            <ListItemText
              primary={<>Revision {r.revision}, closed <DateTimeText value={r.captured_at} />{r.is_latest ? " (latest)" : ""}</>}
              secondary={[
                r.supersedes_revision !== null ? `replaces revision ${r.supersedes_revision}` : "",
                r.correction_reason ? `Correction: ${r.correction_reason}` : "",
              ].filter(Boolean).join(" - ") || "First close of the day"}
            />
          </ListItem>
        ))}
      </List>
    </Box>
  );
}

function ClosedPanel({ snapshot, view }: { snapshot: DailyClosedSnapshot | null; view: DailyProgressView }) {
  if (!snapshot) {
    return (
      <Paper component="section" aria-label="Closed snapshot" sx={{ p: 2 }}>
        <Typography variant="h2" component="h2" sx={{ fontSize: "1.2rem", mb: 1 }}>Closed snapshot</Typography>
        <Typography color="text.secondary">
          {view.is_today
            ? "Today is still open, so there is no closed snapshot yet. The figures above are live. The day is closed and recorded after it ends."
            : "No closed snapshot has been recorded for this date. The figures above are live."}
        </Typography>
      </Paper>
    );
  }
  const names = new Map([...view.kpis, ...view.unsupported_kpis].map((k) => [k.kpi_code, k.kpi_name]));
  return (
    <Paper component="section" aria-label="Closed snapshot" sx={{ p: 2, bgcolor: "action.hover" }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <Typography variant="h2" component="h2" sx={{ fontSize: "1.2rem" }}>
          Closed snapshot - revision {snapshot.revision}, closed <DateTimeText value={snapshot.captured_at} />
        </Typography>
        <Chip size="small" color="primary" variant="outlined" label="Frozen record, not live" />
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        This is what was recorded when the day was closed (formula {snapshot.formula_version}). It is never changed afterwards; a correction is a new revision.
        {snapshot.correction_reason ? ` Correction reason: ${snapshot.correction_reason}` : ""}
      </Typography>
      {snapshot.differs ? (
        <Alert severity="warning" sx={{ mb: 1 }}>
          The live figures now differ from this closed snapshot, for example because leave was approved afterwards or a source record changed. The snapshot has not been rewritten.
          <List dense aria-label="Differences from the closed snapshot">
            {snapshot.differences.map((diff, i) => (
              <ListItem key={`${diff.kpi}-${diff.field}-${diff.date ?? ""}-${i}`} disableGutters>
                <ListItemText
                  primary={`${diff.kpi ? (names.get(diff.kpi) ?? diff.kpi) : "Month"}: ${differenceFieldLabel(diff.field)}${diff.date ? ` on ${diff.date}` : ""}`}
                  secondary={diff.field === "source_records"
                    ? "A source record changed since the day was closed."
                    : `Closed: ${differenceValue(diff.closed)}; now: ${differenceValue(diff.now)}`}
                />
              </ListItem>
            ))}
          </List>
        </Alert>
      ) : (
        <Alert severity="success" sx={{ mb: 1 }}>The live figures match this closed snapshot.</Alert>
      )}
      {snapshot.results.kpis.length > 0 && <ClosedKpiTable kpis={snapshot.results.kpis} view={view} />}
      <SnapshotHistory history={view.snapshot_history ?? []} />
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>Digest {snapshot.digest.slice(0, 16)}</Typography>
    </Paper>
  );
}

export function DayView({ view, own }: { view: DailyProgressView; own: boolean }) {
  const cal = view.calendar;
  const active = view.plan.state === "ACTIVE";
  return (
    <Stack spacing={2}>
      {!active && (
        <Alert severity="info">
          {PLAN_STATE_LABEL[view.plan.state]}: {view.plan.reason || "No daily progress is calculated for this date."}
        </Alert>
      )}
      {view.month_locked && <Alert severity="info">This month's KRA is finalized. Remarks are locked.</Alert>}
      {cal && (
        <Paper component="section" aria-label="Eligible days" sx={{ p: 2 }}>
          <Typography variant="h2" component="h2" sx={{ fontSize: "1.2rem", mb: 1 }}>Eligible days</Typography>
          <Typography>Eligibility of this day: <strong>{plainNumber(cal.weight)}</strong></Typography>
          <Typography>{dayExplanation(cal)}</Typography>
          <Typography>Total eligible days in the month: <strong>{plainNumber(cal.total_eligible_units)}</strong></Typography>
          <Typography>Eligible days from the start of the month to this date: <strong>{plainNumber(cal.cumulative_units)}</strong></Typography>
          {cal.leave_on_date.length > 0 && (
            <List dense aria-label="Approved leave on this date">
              {cal.leave_on_date.map((fact, i) => <ListItem key={`${fact.source}-${fact.id ?? i}`} disableGutters><ListItemText primary={leaveFactText(fact)} /></ListItem>)}
            </List>
          )}
        </Paper>
      )}
      {active && (
        <Stack spacing={2} component="section" aria-label="Live figures">
          <Stack direction="row" spacing={1} alignItems="center">
            <Typography variant="h2" component="h2" sx={{ fontSize: "1.2rem" }}>Live figures</Typography>
            <Typography variant="caption" color="text.secondary">current values, calculated <DateTimeText value={view.generated_at} /></Typography>
          </Stack>
          {view.kpis.length === 0 && view.unsupported_kpis.length === 0 && <Typography color="text.secondary">This plan has no KPI lines.</Typography>}
          {view.kpis.map((line) => <KpiCard key={line.kpi_id} line={line} date={view.date} own={own} locked={view.month_locked} history={view.remark_history ?? []} />)}
          {view.unsupported_kpis.length > 0 && (
            <Typography variant="h3" component="h3" sx={{ fontSize: "1.05rem" }}>Lines without a daily figure</Typography>
          )}
          {view.unsupported_kpis.map((line) => <UnsupportedCard key={line.kpi_id} line={line} date={view.date} own={own} locked={view.month_locked} history={view.remark_history ?? []} />)}
        </Stack>
      )}
      <ClosedPanel snapshot={view.closed_snapshot} view={view} />
    </Stack>
  );
}
