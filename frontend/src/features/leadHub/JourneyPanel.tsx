/** The guided journey of a lead: YOUR NEXT ACTION, who is responsible, how long is left, what happens next.
 * Everything is read from the server's `lead.journey` (real SLA rows, real abilities). The browser never calculates,
 * restarts or extends a deadline; it only ticks the display of the server's remaining time (SlaClockChip). The action
 * itself is the existing, version-checked form further down the page (its backend permission check stays the authority). */
import { Alert, Box, Button, Chip, Divider, Paper, Stack, Typography } from "@mui/material";
import { Link as RouterLink } from "react-router-dom";


import { DateTimeText } from "../../components/DateTimeText";
import { journeyLink } from "./journeyTargets";
import { useReturnTarget } from "./returnTo";
import { SlaClockChip } from "./SlaClockChip";
import { fmtRemaining, type Journey, type JourneyLevel, type JourneyStep, type JourneyStepState } from "./leadHubApi";

// Only the server's own state is shown. No Warning/Critical band is drawn: a percentage of the window left is not
// meaningful for working-hours, working-day and same-day clocks that pause outside working time.
const LEVEL: Record<JourneyLevel, { label: string; color: "success" | "error" }> = {
  ON_TRACK: { label: "Within deadline", color: "success" },
  OVERDUE: { label: "Overdue", color: "error" },
};
const CLOCK: Record<string, string> = { WORKING: "working hours", WALL: "clock hours", WORKDAYS: "working days", SAMEDAY: "by end of the working day" };

/** The ALLOWED DURATION of the stage, in the unit the clock is defined in. It is a length of time, never a time left. */
function allowedText(s: JourneyStep): string {
  const x = s.sla;
  if (!x) return "";
  if (x.clock === "WORKDAYS") return `${x.working_days} ${CLOCK.WORKDAYS}`;
  if (x.clock === "SAMEDAY") return "the same working day (until the end of working time)";
  return x.clock === "WORKING" ? `${x.hours} ${CLOCK.WORKING} (the clock pauses outside working time)` : `${x.hours} ${CLOCK.WALL}`;
}

const STATE_CHIP: Record<JourneyStepState, { label: string; color: "default" | "success" | "primary" | "info" | "warning"; outlined?: boolean }> = {
  done: { label: "Done", color: "success" },
  current: { label: "Now", color: "primary" },
  waiting: { label: "Waiting", color: "info" },
  available: { label: "Available", color: "info", outlined: true },
  stopped: { label: "Stopped", color: "default" },
  locked: { label: "Locked", color: "default", outlined: true },
  not_applicable: { label: "Not applicable", color: "default", outlined: true },
  not_triggered: { label: "Only if needed", color: "default", outlined: true },
  skipped: { label: "Skipped", color: "default", outlined: true },
};
const QUIET: JourneyStepState[] = ["locked", "not_applicable", "not_triggered", "skipped"];

/** One row of the list: either a plain step or a milestone that groups consecutive sub-statuses (Contact, Documents). */
type Row = { kind: "step"; step: JourneyStep } | { kind: "milestone"; key: string; label: string; steps: JourneyStep[] };
function toRows(steps: JourneyStep[]): Row[] {
  const rows: Row[] = [];
  for (const s of steps) {
    const last = rows[rows.length - 1];
    if (s.group && last?.kind === "milestone" && last.key === s.group.key) last.steps.push(s);
    else if (s.group) rows.push({ kind: "milestone", key: s.group.key, label: s.group.label, steps: [s] });
    else rows.push({ kind: "step", step: s });
  }
  return rows;
}
/** The milestone's own chip, derived from its sub-steps only (the sub-steps stay the source of truth and stay visible). */
function milestoneChip(steps: JourneyStep[]): { state: JourneyStepState | "in_progress"; label: string; color: "default" | "success" | "primary" | "info"; outlined: boolean } {
  const st = steps.map((x) => x.state);
  if (st.includes("current")) return { state: "current", label: "Now", color: "primary", outlined: false };
  if (st.includes("waiting")) return { state: "waiting", label: "Waiting", color: "info", outlined: false };
  if (st.every((x) => x === "done")) return { state: "done", label: "Done", color: "success", outlined: false };
  if (st.includes("done")) return { state: "in_progress", label: "In progress", color: "info", outlined: true };
  return { state: "locked", label: "Locked", color: "default", outlined: true };
}

function Who({ s }: { s: JourneyStep }) {
  return <>{s.responsible?.full_name ?? (s.queue || s.state === "current" ? `${s.department.name} queue` : s.department.name)}</>;
}

function StepLine({ s, nested = false, open }: { s: JourneyStep; nested?: boolean; open?: { to: ReturnType<typeof journeyLink>; state: unknown } }) {
  const chip = STATE_CHIP[s.state];
  return (
    <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
      <Chip size="small" label={chip.label} color={chip.color} variant={chip.outlined ? "outlined" : "filled"} />
      <Typography sx={{ fontWeight: s.state === "current" ? 700 : 400, color: QUIET.includes(s.state) ? "text.secondary" : "text.primary", fontSize: nested ? "0.9rem" : undefined }}>{s.title}</Typography>
      <Typography variant="caption" color="text.secondary">{s.department.name}{s.responsible ? ` · ${s.responsible.full_name}` : ""}</Typography>
      {s.sla && s.state === "done" && <SlaClockChip sla={s.sla} />}
      {open?.to && <Button size="small" component={RouterLink} to={open.to} state={open.state} aria-label={`Open the form for ${s.title}`}>Open form</Button>}
      {s.state === "locked" && !s.sla_defined && <Typography variant="caption" color="text.secondary">No time limit defined</Typography>}
    </Stack>
  );
}

export function JourneyPanel({ journey, leadId }: { journey: Journey; leadId: number }) {
  const back = useReturnTarget();
  const cur = journey.steps.find((s) => s.key === journey.current) ?? null;
  const sla = cur?.sla ?? null;
  const waiting = !cur && !journey.finished && !journey.closed ? journey.steps.find((s) => s.state === "waiting") ?? null : null;
  const rows = toRows(journey.steps);
  const link = (action: string | null) => (action ? journeyLink(action, leadId) : null);
  // Another actionable step that is not the highlighted one (e.g. the second product awaiting a response) gets its own button to ITS form.
  const rowOpen = (s: JourneyStep) => (s.key !== journey.current && s !== waiting && s.can_act && ["current", "waiting", "available"].includes(s.state) && link(s.action) ? { to: link(s.action), state: back.state } : undefined);
  return (
    <Paper sx={{ p: 2 }} aria-labelledby="journey-title">
      <Typography id="journey-title" variant="h3" component="h2">{journey.finished ? "Journey complete" : journey.closed ? "Journey stopped" : "Your next action"}</Typography>

      {journey.stage && <Typography variant="body2" color="text.secondary">The lead is at: <strong>{journey.stage.label}</strong></Typography>}
      {cur && (
        <Box sx={{ mt: 1, p: 2, borderRadius: 1, border: 2, borderColor: cur.level === "OVERDUE" ? "error.main" : "primary.main" }} aria-label="Current action">
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", gap: 1 }}>
            <Typography variant="h4" component="h3">{cur.title}</Typography>
            <Chip size="small" label={cur.department.name} variant="outlined" />
            {cur.level && <Chip size="small" color={LEVEL[cur.level].color} label={LEVEL[cur.level].label} />}
          </Stack>
          <Typography sx={{ mt: 0.5 }}>{cur.instruction}</Typography>
          <Typography variant="body2" color="text.secondary">Responsible: <Who s={cur} /></Typography>
          {sla ? (
            <Stack spacing={0.5} sx={{ mt: 1 }}>
              {/* The ONE countdown. The text below states the deadline and the allowed duration; it never repeats the time left. */}
              <SlaClockChip sla={sla} />
              <Typography variant="body2" aria-label="SLA deadline">
                Deadline: <strong><DateTimeText value={sla.due_at} /></strong> · Started <DateTimeText value={sla.started_at} />
              </Typography>
              <Typography variant="body2" color="text.secondary" aria-label="SLA allowed duration">
                Allowed duration: {allowedText(cur)}.
                {sla.state === "RUNNING" && sla.clock !== "WALL" ? " The countdown above is calendar time until the deadline, not working hours remaining." : ""}
              </Typography>
              {sla.state === "OVERDUE" && (
                <Alert severity="error">
                  Overdue by {fmtRemaining(sla.overdue_seconds)}. The original deadline was <DateTimeText value={sla.due_at} /> and is never moved.
                  {sla.reason_required ? " An overdue reason is still required." : sla.reason ? ` Reason recorded: ${sla.reason.text}` : ""}
                </Alert>
              )}
            </Stack>
          ) : (
            !cur.sla_defined && <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>No time limit is defined for this step.</Typography>
          )}
          {cur.can_act && link(cur.action)
            ? <Button sx={{ mt: 1 }} variant="contained" component={RouterLink} to={link(cur.action)!} state={back.state}>Go to the form</Button>
            : <Alert severity="info" sx={{ mt: 1 }}>This step belongs to <Who s={cur} />. You can follow it here; only they can complete it.</Alert>}
          {journey.next && (
            <Typography variant="body2" sx={{ mt: 1 }}>
              <strong>Then:</strong> {journey.next.title} ({journey.next.department.name}{journey.next.responsible ? `, ${journey.next.responsible.full_name}` : ""})
            </Typography>
          )}
        </Box>
      )}
      {waiting && (
        <Alert severity="info" sx={{ mt: 1 }} aria-label="Waiting step">
          <strong>{waiting.title}</strong>: {waiting.instruction}
          {waiting.can_act && link(waiting.action) && (
            <Button size="small" sx={{ ml: 1 }} component={RouterLink} to={link(waiting.action)!} state={back.state}>Go to the form</Button>
          )}
        </Alert>
      )}
      {!cur && !waiting && !journey.finished && !journey.closed && <Alert severity="info" sx={{ mt: 1 }}>Nothing is waiting on you here right now.</Alert>}

      <Divider sx={{ my: 1.5 }} />
      <Stack component="ol" spacing={0.75} sx={{ m: 0, pl: 0, listStyle: "none" }} aria-label="Journey steps">
        {rows.map((r) => {
          if (r.kind === "step") return <li key={r.step.key} aria-current={r.step.state === "current" ? "step" : undefined}><StepLine s={r.step} open={rowOpen(r.step)} /></li>;
          const m = milestoneChip(r.steps);
          return (
            <li key={`milestone-${r.key}`} aria-label={`${r.label} milestone`} aria-current={m.state === "current" ? "step" : undefined}>
              <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                <Chip size="small" label={m.label} color={m.color} variant={m.outlined ? "outlined" : "filled"} />
                <Typography sx={{ fontWeight: m.state === "current" ? 700 : 400, color: m.state === "locked" ? "text.secondary" : "text.primary" }}>{r.label}</Typography>
              </Stack>
              {/* The real sub-statuses stay visible: the employee sees exactly which underlying action is pending. */}
              <Stack component="ol" spacing={0.5} sx={{ m: 0, mt: 0.5, pl: 3, listStyle: "none" }} aria-label={`${r.label} steps`}>
                {r.steps.map((s) => <li key={s.key} aria-current={s.state === "current" ? "step" : undefined}><StepLine s={s} nested open={rowOpen(s)} /></li>)}
              </Stack>
            </li>
          );
        })}
      </Stack>
    </Paper>
  );
}
