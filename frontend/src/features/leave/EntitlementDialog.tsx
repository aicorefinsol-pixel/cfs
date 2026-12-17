/** Enter, edit or correct an employee entitlement (HR). Nothing is prefilled. Once the employee, the
 * leave type and the leave year are chosen the server previews what the entitlement would be: the
 * method and the amount of an annual or monthly entitlement come from the leave policy and cannot
 * be typed here; only a manual entitlement takes a number of days, and it needs a reason and
 * evidence. A server problem for a field that is not shown right now is listed by name, not lost. */
import { Alert, Autocomplete, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { fieldError, useLeaveMutation, useLeaveTypes } from "./api";
import {
  entitlementApi, METHOD_LABEL, useEntitlementEmployees, useEntitlementPreview,
  type Entitlement, type EntitlementEmployee,
} from "./entitlementApi";
import { ServerProblems } from "./LifecycleDialogs";

export type EntitlementDialogMode = "create" | "edit" | "correct";

const LABEL: Record<string, string> = {
  employee: "Employee", leave_type: "Leave type", year_start: "Leave year", days: "Days", reason: "Reason",
  evidence: "Evidence", effective_from: "Effective from", digest: "Digest",
};

export function EntitlementDialog({ mode, entitlement, onClose }: {
  mode: EntitlementDialogMode; entitlement?: Entitlement; onClose: () => void;
}) {
  const creating = mode === "create";
  const [search, setSearch] = useState("");
  const [employee, setEmployee] = useState<EntitlementEmployee | null>(null);
  const [leaveType, setLeaveType] = useState(entitlement?.leave_type_code ?? "");
  const [yearStart, setYearStart] = useState(entitlement?.year_start ?? "");
  const [days, setDays] = useState(entitlement && mode === "edit" ? entitlement.days : "");
  const [reason, setReason] = useState(entitlement && mode === "edit" ? entitlement.reason : "");
  const [evidence, setEvidence] = useState(entitlement && mode === "edit" ? entitlement.evidence : "");
  const [effectiveFrom, setEffectiveFrom] = useState(entitlement && mode === "edit" && entitlement.kind !== "ENTRY" ? entitlement.effective_from : "");

  const types = useLeaveTypes();
  const employees = useEntitlementEmployees(search, creating);
  const employeeId = creating ? employee?.id : entitlement?.employee;
  const wantsDate = mode === "correct" || (mode === "edit" && entitlement?.kind !== "ENTRY");
  const preview = useEntitlementPreview(
    { employee: String(employeeId ?? ""), leave_type: leaveType, year_start: yearStart, effective_from: wantsDate && effectiveFrom ? effectiveFrom : undefined },
    !!employeeId && !!leaveType && !!yearStart,
  );
  const manual = preview.data?.days_entered_by_hr ?? entitlement?.method === "MANUAL_VERIFIED";
  const wordsShown = mode !== "create" || manual;

  const body = (): Record<string, unknown> => {
    if (mode === "create") {
      return { employee: employee?.id, leave_type: leaveType, year_start: yearStart, ...(manual ? { days, reason, evidence } : {}) };
    }
    if (mode === "correct") {
      return { reason, evidence, ...(manual ? { days } : {}), ...(effectiveFrom ? { effective_from: effectiveFrom } : {}) };
    }
    const changed: Record<string, unknown> = {};
    if (manual && days !== entitlement?.days) changed.days = days;
    if (reason !== entitlement?.reason) changed.reason = reason;
    if (evidence !== entitlement?.evidence) changed.evidence = evidence;
    if (wantsDate && effectiveFrom && effectiveFrom !== entitlement?.effective_from) changed.effective_from = effectiveFrom;
    return changed;
  };
  const mutation = useLeaveMutation<void, unknown>(
    () => mode === "create" ? entitlementApi.create(body())
      : mode === "correct" ? entitlementApi.correct((entitlement as Entitlement).id, body())
      : entitlementApi.update((entitlement as Entitlement).id, body()),
    onClose,
  );
  const err = (key: string) => fieldError(mutation.error, key);
  const shown = new Set(["leave_type", "year_start", "employee", ...(manual ? ["days"] : []), ...(wordsShown ? ["reason", "evidence"] : []), ...(wantsDate ? ["effective_from"] : [])]);
  const hiddenProblems = mutation.error instanceof ApiError
    ? Object.entries(mutation.error.fields ?? {}).filter(([key]) => !shown.has(key))
      .flatMap(([key, messages]) => (Array.isArray(messages) ? messages : [String(messages)]).map((m) => `${LABEL[key] ?? key}: ${m}`))
    : [];

  const title = mode === "create" ? "Enter an employee entitlement"
    : mode === "correct" ? `Correct the entitlement of ${entitlement?.employee_name}`
    : `Edit the entitlement draft of ${entitlement?.employee_name}`;
  const p = preview.data;
  const ready = mode === "create" ? !!p && !preview.error : true;

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="entitlement-dialog-title">
      <DialogTitle id="entitlement-dialog-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          <Alert severity="info">
            An entitlement counts for nothing until a different authorised person verifies it. Annual and monthly values come from the leave
            policy and cannot be changed here; a manual entitlement needs a reason and evidence.
          </Alert>
          <ServerProblems error={mutation.error} skip={[...shown]} />
          {hiddenProblems.length > 0 && (
            <Alert severity="error">
              <ul aria-label="Hidden field problems" style={{ margin: 0, paddingLeft: 20 }}>{hiddenProblems.map((line) => <li key={line}>{line}</li>)}</ul>
            </Alert>
          )}
          {creating ? (
            <Autocomplete
              options={employees.data ?? []} value={employee} onChange={(_, value) => setEmployee(value)}
              inputValue={search} onInputChange={(_, value) => setSearch(value)}
              getOptionLabel={(o) => `${o.full_name}${o.employee_code ? ` (${o.employee_code})` : ""}`}
              getOptionDisabled={(o) => !!o.blocked_reason || o.is_you}
              isOptionEqualToValue={(a, b) => a.id === b.id}
              renderOption={(props, o) => (
                <li {...props} key={o.id}>
                  <Stack>
                    <span>{o.full_name} {o.employee_code ? `(${o.employee_code})` : ""} - {o.department}</span>
                    {(o.blocked_reason || o.is_you) && <Typography variant="caption" color="text.secondary">{o.is_you ? "You cannot enter your own entitlement." : o.blocked_reason}</Typography>}
                  </Stack>
                </li>
              )}
              renderInput={(params) => <TextField {...params} size="small" label="Employee" error={!!err("employee")} helperText={err("employee")} />}
            />
          ) : (
            <Typography><strong>{entitlement?.employee_name}</strong> - {entitlement?.leave_type_name}, leave year starting {entitlement?.year_start}</Typography>
          )}
          {creating && (
            <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
              <TextField select fullWidth size="small" label="Leave type" value={leaveType} onChange={(e) => setLeaveType(e.target.value)} error={!!err("leave_type")} helperText={err("leave_type") ?? "Leave without pay never generates a paid entitlement."}>
                {(types.data ?? []).filter((t) => t.generates_balance && t.is_active).map((t) => <MenuItem key={t.code} value={t.code}>{t.code} - {t.name}</MenuItem>)}
              </TextField>
              <TextField fullWidth size="small" type="date" label="First day of the leave year" value={yearStart} onChange={(e) => setYearStart(e.target.value)}
                slotProps={{ inputLabel: { shrink: true } }} error={!!err("year_start")} helperText={err("year_start") ?? "The first day of a leave year of the active leave-year setting."} />
            </Stack>
          )}
          {preview.error && <ApiErrorAlert error={preview.error} />}
          {p && (
            <Alert severity="success" aria-label="What this entitlement would be">
              <div><strong>{METHOD_LABEL[p.method] ?? p.method}</strong> - leave year {p.year_start} to {p.year_end}</div>
              <div>Takes effect on {p.effective_from} (joined {p.joining_date}). Leave policy version {p.policy_version} applies on that date.</div>
              {p.derived_days !== null && <div>Days: {p.derived_days} (from the policy; it cannot be changed here)</div>}
              {creating && p.current_entitlement && <div>A verified entitlement already exists for this leave year: use a correction to change it.</div>}
              {creating && p.draft_entitlement && <div>An entitlement is already awaiting verification for this leave year.</div>}
            </Alert>
          )}
          {p?.warnings.map((w) => <Alert key={w} severity="warning">{w}</Alert>)}
          {wantsDate && (
            <TextField size="small" type="date" label="Effective from" value={effectiveFrom} onChange={(e) => setEffectiveFrom(e.target.value)}
              slotProps={{ inputLabel: { shrink: true } }} error={!!err("effective_from")}
              helperText={err("effective_from") ?? "Optional: a later date applies the leave policy version in force on that date. Nothing is pro-rated."} />
          )}
          {manual && (
            <TextField size="small" type="number" label="Days" value={days} onChange={(e) => setDays(e.target.value)}
              slotProps={{ htmlInput: { min: 0, step: 0.5 } }} error={!!err("days")} helperText={err("days") ?? "Entered by HR; verified independently."} />
          )}
          {wordsShown && (
            <>
              <TextField size="small" label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} error={!!err("reason")} helperText={err("reason")} />
              <TextField size="small" label="Evidence or reference" value={evidence} onChange={(e) => setEvidence(e.target.value)} error={!!err("evidence")} helperText={err("evidence")} />
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!ready || mutation.isPending} onClick={() => mutation.mutate()}>
          {mode === "create" ? "Enter entitlement" : mode === "correct" ? "Start correction" : "Save draft"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
