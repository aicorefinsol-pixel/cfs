/** New draft / edit draft of a leave-year configuration (start and end month + day, effective
 * dates, note). Every field starts empty ("Not configured"); nothing is prefilled. A new draft
 * sends only the entered values; an edit sends only what changed (empty = not configured). */
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField } from "@mui/material";
import { useState } from "react";

import { fieldError, leaveApi, useLeaveMutation, type LeaveYear } from "./api";
import { ServerProblems } from "./LifecycleDialogs";
import { MONTHS, NOT_CONFIGURED, yearEndRule } from "./labels";

type Form = Record<string, string>;
const KEYS = ["year_start_month", "year_start_day", "year_end_month", "year_end_day", "effective_from", "effective_to", "note"] as const;
const NUMERIC = new Set(["year_start_month", "year_start_day", "year_end_month", "year_end_day"]);

function typed(key: string, raw: string): unknown {
  if (key === "note") return raw;
  if (raw === "") return null;
  return NUMERIC.has(key) ? Number(raw) : raw;
}

function buildBody(initial: Form, form: Form, creating: boolean): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  for (const key of KEYS) {
    if (creating ? form[key] !== "" : form[key] !== initial[key]) body[key] = typed(key, form[key]);
  }
  return body;
}

export function LeaveYearDialog({ year, onClose }: { year: LeaveYear | null; onClose: () => void }) {
  const creating = year === null;
  const [initial] = useState<Form>(() => Object.fromEntries(KEYS.map((k) => {
    const v = year ? (year as unknown as Record<string, unknown>)[k] : "";
    return [k, v === null || v === undefined ? "" : String(v)];
  })));
  const [form, setForm] = useState<Form>(initial);
  const set = (key: string) => (value: string) => setForm((f) => ({ ...f, [key]: value }));
  const mutation = useLeaveMutation<void, unknown>(
    () => creating
      ? leaveApi.create<LeaveYear>("years", buildBody(initial, form, true))
      : leaveApi.update<LeaveYear>("years", year.id, buildBody(initial, form, false)),
    onClose,
  );
  const err = (key: string) => fieldError(mutation.error, key);
  const missing = Object.entries(year?.missing_for_activation ?? {});
  const problems = Object.entries(year?.current_problems ?? {});

  const month = (key: string, label: string) => (
    <TextField select fullWidth size="small" label={label} value={form[key]} onChange={(e) => set(key)(e.target.value)} slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
      error={!!err(key)} helperText={err(key)}>
      <MenuItem value="">{NOT_CONFIGURED}</MenuItem>
      {MONTHS.map((m, i) => <MenuItem key={m} value={String(i + 1)}>{m}</MenuItem>)}
    </TextField>
  );
  const day = (key: string, label: string) => (
    <TextField fullWidth size="small" type="number" label={label} value={form[key]} onChange={(e) => set(key)(e.target.value)}
      slotProps={{ htmlInput: { min: 1, max: 31, step: 1 } }} error={!!err(key)} helperText={err(key) ?? `${NOT_CONFIGURED} when empty`} />
  );

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="year-draft-title">
      <DialogTitle id="year-draft-title">{creating ? "New leave year draft" : `Edit leave year draft, version ${year.version}`}</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          <Alert severity="info">Changing the leave year never resets or rewrites any balance.</Alert>
          {missing.length > 0 && (
            <Alert severity="warning">
              <strong>Still to configure</strong>
              <ul aria-label="Still to configure" style={{ margin: "4px 0 0", paddingLeft: 20 }}>
                {missing.map(([field, message]) => <li key={field}>{message}</li>)}
              </ul>
            </Alert>
          )}
          {problems.length > 0 && (
            <Alert severity="error">
              <ul aria-label="Current problems" style={{ margin: 0, paddingLeft: 20 }}>
                {problems.map(([field, message]) => <li key={field}>{message}</li>)}
              </ul>
            </Alert>
          )}
          <ServerProblems error={mutation.error} skip={[...KEYS]} />
          <Stack direction="row" spacing={2}>{month("year_start_month", "Year starts in month")}{day("year_start_day", "Start day")}</Stack>
          <Stack direction="row" spacing={2}>{month("year_end_month", "Year ends in month")}{day("year_end_day", "End day")}</Stack>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField fullWidth size="small" type="date" label="Effective from" value={form.effective_from}
              onChange={(e) => set("effective_from")(e.target.value)} slotProps={{ inputLabel: { shrink: true } }}
              error={!!err("effective_from")} helperText={err("effective_from")} />
            <TextField fullWidth size="small" type="date" label="Effective to" value={form.effective_to}
              onChange={(e) => set("effective_to")(e.target.value)} slotProps={{ inputLabel: { shrink: true } }}
              error={!!err("effective_to")} helperText={err("effective_to") ?? `Leave empty for no end date. ${yearEndRule(Number(form.year_start_month) || null, Number(form.year_start_day) || null)}`} />
          </Stack>
          <TextField fullWidth size="small" label="Note" value={form.note} onChange={(e) => set("note")(e.target.value)}
            multiline minRows={2} error={!!err("note")} helperText={err("note")} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={mutation.isPending} onClick={() => mutation.mutate()}>
          {creating ? "Create draft" : "Save draft"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
