/** Central Follow-ups panel at the top of the Leads page (Dec 2026): Loan and Operations only.
 *
 * It lists the SourcingFollowUp rows the call log already creates (no second record). The SERVER decides who gets
 * it and which leads are in it (`enabled`, department scoping); this component never filters data to hide it.
 * Mark done and Reschedule call the same endpoints, with the same server-side permission checks, as the Follow-ups
 * table inside a lead. Every call-log / follow-up mutation invalidates ["sourcing"], so the panel refreshes with them;
 * it also re-polls every minute so a colleague's new follow-up appears without a reload. */
import { Box, Button, Chip, Paper, Stack, ToggleButton, ToggleButtonGroup, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { sourcingApi, type PanelFollowUp } from "../sourcing/sourcingApi";
import { ReasonDialog, localToIso } from "../sourcing/workspaceShared";

export const FOLLOW_UP_PANEL_KEY = ["sourcing", "follow-up-panel"] as const;
const COMPACT_ROWS = 5;

const STATE: Record<PanelFollowUp["state"], { label: string; color: "error" | "warning" | "info" | "success"; bg: string; bar: string }> = {
  OVERDUE: { label: "Overdue", color: "error", bg: "#FDF1F1", bar: "#D32F2F" },
  TODAY: { label: "Due today", color: "warning", bg: "#FFF8EC", bar: "#ED8B00" },
  UPCOMING: { label: "Upcoming", color: "info", bg: "#F2F7FE", bar: "#1D5FD0" },
  COMPLETED: { label: "Completed", color: "success", bg: "#F3FAF4", bar: "#2E7D32" },
};

function Stat({ label, value, tone }: { label: string; value: number; tone: "OVERDUE" | "TODAY" | "UPCOMING" }) {
  const s = STATE[tone];
  return (
    <Box role="group" aria-label={label} sx={{ flex: 1, minWidth: 96, borderRadius: 2, bgcolor: s.bg, borderLeft: `4px solid ${s.bar}`, px: 1.5, py: 0.75 }}>
      <Typography variant="caption" color="text.secondary" component="div">{label}</Typography>
      <Typography component="div" sx={{ fontWeight: 700, fontSize: "1.4rem", lineHeight: 1.2 }} aria-label={`${label} count`}>{value}</Typography>
    </Box>
  );
}

export function CentralFollowUpsPanel() {
  const qc = useQueryClient();
  const [view, setView] = useState<"pending" | "completed">("pending");
  const [dept, setDept] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [resched, setResched] = useState<PanelFollowUp | null>(null);
  const q = useQuery({
    queryKey: [...FOLLOW_UP_PANEL_KEY, view, dept],
    queryFn: () => sourcingApi.followUpPanel(view, dept),
    refetchInterval: 60000,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["sourcing"] });
  const complete = useMutation({ mutationFn: (id: number) => sourcingApi.completeFollowUp(id), onSuccess: refresh });
  const reschedule = useMutation({
    mutationFn: ({ fu, reason, when }: { fu: PanelFollowUp; reason: string; when: string }) => sourcingApi.rescheduleFollowUp(fu.id, localToIso(when), reason),
    onSuccess: () => { setResched(null); refresh(); },
  });
  const data = q.data;
  // An older server without the endpoint (404) simply has no panel; any other failure is shown.
  if (q.isError) return q.error instanceof ApiError && q.error.status === 404 ? null : <ApiErrorAlert error={q.error} />;
  if (!data || !data.enabled) return null; // not for this account (the server says so), or still loading
  const rows = showAll ? data.results : data.results.slice(0, COMPACT_ROWS);
  const hidden = data.results.length - rows.length;
  const multi = data.departments.length > 1;
  return (
    <Paper component="section" aria-labelledby="central-fu-title" variant="outlined"
      sx={{ p: { xs: 1.5, md: 2 }, borderRadius: 3, borderColor: "#C9DAF5", bgcolor: "#FBFDFF" }}>
      <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 1 }}>
        <Typography id="central-fu-title" variant="h3" component="h2">Follow-ups</Typography>
        <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", gap: 1 }}>
          {multi && (
            <ToggleButtonGroup size="small" exclusive value={dept} aria-label="Department" onChange={(_, v: string | null) => { if (v !== null) setDept(v); }}>
              <ToggleButton value="">Both</ToggleButton>
              <ToggleButton value="LOAN">Loan</ToggleButton>
              <ToggleButton value="OPS">Operations</ToggleButton>
            </ToggleButtonGroup>
          )}
          <ToggleButtonGroup size="small" exclusive value={view} aria-label="Follow-up view" onChange={(_, v: "pending" | "completed" | null) => { if (v) { setView(v); setShowAll(false); } }}>
            <ToggleButton value="pending">Pending</ToggleButton>
            <ToggleButton value="completed">Completed ({data.counts.completed})</ToggleButton>
          </ToggleButtonGroup>
        </Stack>
      </Stack>
      <Stack direction="row" spacing={1} sx={{ my: 1.5 }}>
        <Stat label="Overdue" value={data.counts.overdue} tone="OVERDUE" />
        <Stat label="Due today" value={data.counts.today} tone="TODAY" />
        <Stat label="Upcoming" value={data.counts.upcoming} tone="UPCOMING" />
      </Stack>
      {data.results.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {view === "pending" ? "No pending follow-ups. They appear here as soon as a call is logged with a next follow-up." : "No completed follow-ups yet."}
        </Typography>
      )}
      <Stack component="ul" spacing={1} aria-label={view === "pending" ? "Pending follow-ups" : "Completed follow-ups"} sx={{ listStyle: "none", m: 0, p: 0 }}>
        {rows.map((f) => {
          const s = STATE[f.state];
          return (
            <Box component="li" key={f.id} aria-label={`${f.lead_no} follow-up ${s.label}`}
              sx={{ borderRadius: 2, bgcolor: s.bg, borderLeft: `4px solid ${s.bar}`, p: 1.25 }}>
              <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ justifyContent: "space-between", alignItems: { md: "center" } }}>
                <Box sx={{ minWidth: 0 }}>
                  <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
                    <Typography component="span" sx={{ fontWeight: 600 }}>{f.lead_no} · {f.name}</Typography>
                    <Chip size="small" variant="outlined" label={f.department.name} />
                    <Chip size="small" color={s.color} variant="outlined" label={s.label} />
                  </Stack>
                  <Typography variant="body2" sx={{ mt: 0.25 }}>
                    <DateTimeText value={f.due_at} /> · {f.assigned_employee?.full_name ?? "Unassigned"}
                    {f.state === "COMPLETED" && f.closed_at ? <> · done <DateTimeText value={f.closed_at} /></> : null}
                  </Typography>
                  {(f.note || f.outcome) && (
                    <Typography variant="body2" color="text.secondary" noWrap sx={{ maxWidth: "100%" }} title={[f.note, f.outcome].filter(Boolean).join(" — ")}>
                      {[f.note, f.outcome].filter(Boolean).join(" — ")}
                    </Typography>
                  )}
                </Box>
                <Stack direction="row" spacing={0.5} sx={{ flexShrink: 0 }}>
                  {f.can_manage && f.state !== "COMPLETED" && (
                    <>
                      <Button size="small" variant="contained" disableElevation disabled={complete.isPending} onClick={() => complete.mutate(f.id)}>Mark done</Button>
                      <Button size="small" variant="outlined" onClick={() => setResched(f)}>Reschedule</Button>
                    </>
                  )}
                  <Button size="small" component={RouterLink} to={`/business-leads/${f.lead_id}/work`}>Open lead</Button>
                </Stack>
              </Stack>
            </Box>
          );
        })}
      </Stack>
      {(hidden > 0 || (showAll && data.results.length > COMPACT_ROWS)) && (
        <Button size="small" sx={{ mt: 1 }} onClick={() => setShowAll(!showAll)}>{showAll ? "Show fewer" : `Show all (${data.results.length})`}</Button>
      )}
      {data.truncated && <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>Showing the first {data.results.length}. Counts above include all of them.</Typography>}
      <ApiErrorAlert error={complete.error} />
      {resched && (
        <ReasonDialog title="Reschedule follow-up" label="Reason for rescheduling" confirm="Reschedule" pending={reschedule.isPending}
          error={reschedule.error} extra={{ label: "New date and time", type: "datetime-local" }} onClose={() => setResched(null)}
          onConfirm={(reason, when) => reschedule.mutate({ fu: resched, reason, when: when ?? "" })} />
      )}
    </Paper>
  );
}
