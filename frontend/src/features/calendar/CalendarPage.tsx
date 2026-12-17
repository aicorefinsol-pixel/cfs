import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Stack, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { calendarApi } from "../../api/endpoints";
import { PERM, type CalendarChange, type CalendarDayKind, type CalendarDayStatus } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";

const KIND_LABEL: Record<CalendarDayKind, string> = { HOLIDAY: "Holiday", SPECIAL_WORKING_DAY: "Special working day" };
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

type Status = CalendarDayStatus["status"];
/** Colour is never the only signal: every cell also carries a text label. */
const STATUS: Record<Status, { label: string; bg: string; fg: string }> = {
  WORKING: { label: "Working", bg: "background.paper", fg: "text.primary" },
  WEEKLY_OFF: { label: "Weekly off", bg: "action.disabledBackground", fg: "text.secondary" },
  HOLIDAY: { label: "Holiday", bg: "warning.light", fg: "warning.contrastText" },
  SPECIAL_WORKING_DAY: { label: "Special working day", bg: "info.light", fg: "info.contrastText" },
};

const rescheduleNote = (r: CalendarChange["rescheduled"] | undefined) => {
  if (!r) return "";
  const parts = [r.moved ? `${r.moved} scheduled task(s) moved` : "", r.suppressed ? `${r.suppressed} removed because they no longer apply` : ""].filter(Boolean);
  return parts.length ? ` ${parts.join(", ")}. Tasks already started or completed were not touched.` : "";
};

/** Company Calendar. HR adds, edits and removes holidays and special working days; Admin and Boss
 * read it. The Saturday rule is dynamic (see the legend), not a fixed list. */
export function CalendarPage() {
  const qc = useQueryClient();
  const { hasPerm } = useAuth();
  const canEdit = hasPerm(PERM.manageCompanyCalendar);
  const today = new Date();
  const [ym, setYm] = useState({ year: today.getFullYear(), month: today.getMonth() + 1 });
  const [dialog, setDialog] = useState<{ mode: "add" | "edit"; day: CalendarDayStatus } | null>(null);
  const [notice, setNotice] = useState("");
  const month = useQuery({ queryKey: ["company-calendar-month", ym.year, ym.month], queryFn: () => calendarApi.month(ym.year, ym.month) });
  const refresh = async () => { await qc.invalidateQueries({ queryKey: ["company-calendar-month"] }); await qc.invalidateQueries({ queryKey: ["company-calendar"] }); };
  const remove = useMutation({
    mutationFn: (id: number) => calendarApi.removeDay(id),
    onSuccess: async (r) => { setNotice(`Removed.${rescheduleNote(r.rescheduled)}`); setDialog(null); await refresh(); },
  });
  const shift = (delta: number) => setYm(({ year, month: m }) => {
    const n = year * 12 + (m - 1) + delta;
    return { year: Math.floor(n / 12), month: (n % 12) + 1 };
  });
  const data = month.data;
  const lead = data ? (new Date(`${data.days[0].date}T00:00:00`).getDay() + 6) % 7 : 0; // Monday-first offset
  return (
    <Stack spacing={2}>
      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 1 }}>
        <Typography variant="h2" component="h1">Company calendar</Typography>
        {!canEdit && <Chip size="small" label="View only. HR maintains the calendar." />}
      </Stack>
      <Alert severity="info">
        {data?.saturday_rule ?? "Sundays are off. 4-Saturday month: 1st and 3rd Saturday work. 5-Saturday month: 1st, 2nd and 4th Saturday work."} A holiday or special working day overrides this pattern.
      </Alert>
      {notice && <Alert severity="success" onClose={() => setNotice("")}>{notice}</Alert>}
      <ApiErrorAlert error={month.error ?? remove.error} />
      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
        <Button onClick={() => shift(-1)} aria-label="Previous month">‹ Prev</Button>
        <Typography variant="h3" component="h2" aria-live="polite" sx={{ minWidth: 170, textAlign: "center" }}>{MONTHS[ym.month - 1]} {ym.year}</Typography>
        <Button onClick={() => shift(1)} aria-label="Next month">Next ›</Button>
        <Button size="small" onClick={() => setYm({ year: today.getFullYear(), month: today.getMonth() + 1 })}>This month</Button>
      </Stack>
      {data && (
        <Stack direction="row" spacing={1} role="status" aria-label="Month counts" useFlexGap sx={{ flexWrap: "wrap" }}>
          <Chip label={`Working days: ${data.counts.working}`} color="primary" />
          <Chip label={`Holidays: ${data.counts.holidays}`} color="warning" variant={data.counts.holidays ? "filled" : "outlined"} />
          <Chip label={`Special working days: ${data.counts.special_working_days}`} color="info" variant={data.counts.special_working_days ? "filled" : "outlined"} />
          <Chip label={`Weekly offs: ${data.counts.weekly_off}`} variant="outlined" />
          <Chip label={`Saturdays in month: ${data.saturdays_in_month}`} variant="outlined" />
        </Stack>
      )}
      <Stack direction="row" spacing={2} aria-label="Legend" useFlexGap sx={{ flexWrap: "wrap" }}>
        {(Object.keys(STATUS) as Status[]).map((k) => (
          <Stack key={k} direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
            <Box sx={{ width: 16, height: 16, borderRadius: 0.5, border: 1, borderColor: "divider", bgcolor: STATUS[k].bg }} aria-hidden />
            <Typography variant="caption">{STATUS[k].label}</Typography>
          </Stack>
        ))}
      </Stack>
      <Box sx={{ display: "grid", gap: { xs: 0.5, md: 1 }, gridTemplateColumns: "repeat(7, minmax(0, 1fr))" }} role="grid" aria-label={`${MONTHS[ym.month - 1]} ${ym.year}`}>
        {WEEKDAYS.map((w) => <Typography key={w} variant="caption" sx={{ textAlign: "center", fontWeight: 600 }} role="columnheader">{w}</Typography>)}
        {Array.from({ length: lead }).map((_, i) => <Box key={`b${i}`} aria-hidden />)}
        {(data?.days ?? []).map((d) => {
          const st = STATUS[d.status];
          const clickable = canEdit;
          return (
            <Box key={d.date} role="gridcell" component={clickable ? "button" : "div"} type={clickable ? "button" : undefined}
              aria-label={`${formatBusinessDate(d.date)}: ${st.label}${d.name ? `, ${d.name}` : ""}`}
              onClick={clickable ? () => setDialog({ mode: d.entry_id ? "edit" : "add", day: d }) : undefined}
              sx={{ bgcolor: st.bg, color: st.fg, border: 1, borderColor: "divider", borderRadius: 1, p: { xs: 0.5, md: 1 }, minHeight: { xs: 56, md: 84 }, textAlign: "left", font: "inherit", cursor: clickable ? "pointer" : "default", overflow: "hidden" }}>
              <Typography variant="body2" sx={{ fontWeight: 600 }}>{Number(d.date.slice(8))}</Typography>
              <Typography variant="caption" sx={{ display: { xs: "none", sm: "block" }, lineHeight: 1.2 }}>{d.name || (d.status === "WORKING" ? "" : st.label)}</Typography>
            </Box>
          );
        })}
      </Box>
      <Paper variant="outlined" sx={{ p: 2 }} aria-label="Upcoming holidays">
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Upcoming holidays and special days</Typography>
        {!data?.upcoming.length && <Typography variant="body2" color="text.secondary">None scheduled.</Typography>}
        {data?.upcoming.map((u) => (
          <Typography key={u.id} variant="body2">{formatBusinessDate(u.date)} · {u.name} <Chip size="small" sx={{ ml: 1 }} label={KIND_LABEL[u.kind]} color={u.kind === "HOLIDAY" ? "warning" : "info"} /></Typography>
        ))}
      </Paper>
      {dialog && <DayDialog mode={dialog.mode} day={dialog.day} onClose={() => setDialog(null)} onSaved={async (m) => { setNotice(m); setDialog(null); await refresh(); }}
        onRemove={dialog.day.entry_id ? () => remove.mutate(dialog.day.entry_id as number) : undefined} removing={remove.isPending} />}
    </Stack>
  );
}

function DayDialog({ mode, day, onClose, onSaved, onRemove, removing }: {
  mode: "add" | "edit"; day: CalendarDayStatus; onClose: () => void; onSaved: (message: string) => Promise<void>; onRemove?: () => void; removing: boolean;
}) {
  const [kind, setKind] = useState<CalendarDayKind>(day.kind ?? (day.base_working ? "HOLIDAY" : "SPECIAL_WORKING_DAY"));
  const [name, setName] = useState(day.name);
  const [date, setDate] = useState(day.date);
  const save = useMutation({
    mutationFn: () => (mode === "add" ? calendarApi.addDay({ date, kind, name }) : calendarApi.updateDay(day.entry_id as number, { date, kind, name })),
    onSuccess: (r) => onSaved(`${mode === "add" ? "Added" : "Updated"}.${rescheduleNote(r.rescheduled)}`),
  });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>{mode === "add" ? "Add holiday or special working day" : "Edit calendar day"}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ mt: 1 }}>
        <ApiErrorAlert error={save.error} />
        <TextField size="small" label="Date" type="date" value={date} onChange={(e) => setDate(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
        <TextField size="small" select label="Type" value={kind} onChange={(e) => setKind(e.target.value as CalendarDayKind)}>
          {(Object.keys(KIND_LABEL) as CalendarDayKind[]).map((k) => <MenuItem key={k} value={k}>{KIND_LABEL[k]}</MenuItem>)}
        </TextField>
        <TextField size="small" label="Name" value={name} onChange={(e) => setName(e.target.value)} />
        <Typography variant="caption" color="text.secondary">Scheduled recurring tasks that have not started follow the new calendar. Started or completed tasks and finalized months are never changed.</Typography>
      </Stack></DialogContent>
      <DialogActions>
        {onRemove && <Button color="error" disabled={removing} onClick={onRemove} sx={{ mr: "auto" }}>Remove</Button>}
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!date || !name.trim() || save.isPending} onClick={() => save.mutate()}>{mode === "add" ? "Add" : "Save"}</Button>
      </DialogActions>
    </Dialog>
  );
}
