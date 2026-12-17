/** New draft / edit draft of one leave type's policy version. Every field starts empty ("Not
 * configured"): nothing is prefilled and no default is ever invented. A new draft sends only the
 * values that were entered; an edit sends only the values that changed (empty = not configured).
 * Leave without pay (generates_balance = false) has no entitlement and carry-forward is "Not
 * Applicable": the dialog shows that, offers no control, and never sends those keys (the server
 * stores carry-forward as false). A value that no longer applies after a change of method or of the
 * carry-forward choice is not sent as a stale value: on an edit it is cleared (null). */
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { fieldError, leaveApi, useLeaveMutation, type LeavePolicy, type LeaveType } from "./api";
import { ServerProblems } from "./LifecycleDialogs";
import { CONSUMPTION_OPTIONS, ENTITLEMENT_OPTIONS, LAPSE_OPTIONS, NOT_CONFIGURED } from "./labels";

type Form = Record<string, string>;
const KEYS = [
  "weekly_off_consumption", "public_holiday_consumption", "non_working_saturday_consumption", "special_working_day_consumption",
  "notice_days", "emergency_window_days",
  "entitlement_method", "annual_credit_days", "monthly_accrual_days",
  "carry_forward_allowed", "carry_forward_limit_days", "carry_forward_expiry_months", "lapse_rule",
  "effective_from", "effective_to", "note",
] as const;
const INT_KEYS = new Set(["notice_days", "emergency_window_days", "carry_forward_expiry_months"]);
const CHOICE_KEYS = new Set(["weekly_off_consumption", "public_holiday_consumption", "non_working_saturday_consumption",
  "special_working_day_consumption", "entitlement_method", "lapse_rule"]);

const text = (v: unknown) => (v === null || v === undefined ? "" : String(v));
function initialForm(policy: LeavePolicy | null): Form {
  const form: Form = {};
  for (const key of KEYS) form[key] = policy ? text((policy as unknown as Record<string, unknown>)[key]) : "";
  return form;
}

/** The typed API value of one form entry; empty means "not configured" (null, or "" for choices). */
function typed(key: string, raw: string): unknown {
  if (key === "effective_to" || key === "effective_from") return raw === "" ? null : raw;
  if (key === "note") return raw;
  if (raw === "") return CHOICE_KEYS.has(key) ? "" : null;
  if (key === "carry_forward_allowed") return raw === "true";
  if (INT_KEYS.has(key)) return Number(raw);
  return raw;
}

const ENTITLEMENT_KEYS = new Set(["entitlement_method", "annual_credit_days", "monthly_accrual_days"]);
const CARRY_KEYS = new Set(["carry_forward_allowed", "carry_forward_limit_days", "carry_forward_expiry_months", "lapse_rule"]);

const FIELD_LABEL: Record<string, string> = {
  weekly_off_consumption: "Weekly offs", public_holiday_consumption: "Public holidays",
  non_working_saturday_consumption: "Non-working Saturdays", special_working_day_consumption: "Special working days",
  notice_days: "Notice days", emergency_window_days: "Emergency window days",
  entitlement_method: "Entitlement method", annual_credit_days: "Annual credit days", monthly_accrual_days: "Monthly accrual days",
  carry_forward_allowed: "Carry-forward allowed", carry_forward_limit_days: "Carry-forward limit days",
  carry_forward_expiry_months: "Carry-forward expiry months", lapse_rule: "Lapse rule",
  effective_from: "Effective from", effective_to: "Effective to", note: "Note",
};

/** The keys that have a visible control right now (a server error for any other key must still be
 * shown, in the problem list, because there is no field to put it under). */
function shownKeys(form: Form, balance: boolean): Set<string> {
  const shown = new Set(["weekly_off_consumption", "public_holiday_consumption", "non_working_saturday_consumption",
    "special_working_day_consumption", "notice_days", "emergency_window_days", "effective_from", "effective_to", "note"]);
  if (!balance) return shown;
  for (const key of ["entitlement_method", "carry_forward_allowed", "lapse_rule"]) shown.add(key);
  if (form.entitlement_method === "ANNUAL_UPFRONT") shown.add("annual_credit_days");
  if (form.entitlement_method === "MONTHLY_ACCRUAL") shown.add("monthly_accrual_days");
  if (form.carry_forward_allowed !== "false") { shown.add("carry_forward_limit_days"); shown.add("carry_forward_expiry_months"); }
  return shown;
}

/** Whether a value applies to the form as it stands now. */
function applies(key: string, form: Form, balance: boolean): boolean {
  if (!balance && (ENTITLEMENT_KEYS.has(key) || CARRY_KEYS.has(key))) return false; // leave without pay
  if (key === "annual_credit_days") return form.entitlement_method === "ANNUAL_UPFRONT";
  if (key === "monthly_accrual_days") return form.entitlement_method === "MONTHLY_ACCRUAL";
  if (key === "carry_forward_limit_days" || key === "carry_forward_expiry_months") return form.carry_forward_allowed !== "false";
  return true;
}

/** The request body of a create (entered values only) or an edit (changed only). A value that
 * no longer applies is never sent as entered: leave without pay sends none of its entitlement or
 * carry-forward keys, and on an edit of another type a stored value that stopped applying is
 * cleared with null. */
function buildBody(initial: Form, form: Form, creating: boolean, balance: boolean): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  for (const key of KEYS) {
    if (!applies(key, form, balance)) {
      if (!creating && balance && initial[key] !== "") body[key] = null;
      continue;
    }
    if (creating ? form[key] !== "" : form[key] !== initial[key]) body[key] = typed(key, form[key]);
  }
  return body;
}

export function PolicyDraftDialog({ leaveType, policy, onClose }: {
  leaveType: LeaveType; policy: LeavePolicy | null; onClose: () => void;
}) {
  const creating = policy === null;
  const [initial] = useState(() => initialForm(policy));
  const [form, setForm] = useState<Form>(initial);
  const set = (key: string) => (value: string) => setForm((f) => ({ ...f, [key]: value }));
  const balance = leaveType.generates_balance;
  const mutation = useLeaveMutation<void, unknown>(
    () => creating
      ? leaveApi.create<LeavePolicy>("policies", { leave_type: leaveType.code, ...buildBody(initial, form, true, balance) })
      : leaveApi.update<LeavePolicy>("policies", policy.id, buildBody(initial, form, false, balance)),
    onClose,
  );
  const err = (key: string) => fieldError(mutation.error, key);
  const missing = Object.entries(policy?.missing_for_activation ?? {});
  const shown = shownKeys(form, balance);
  // Problems the server reported for a value whose control is hidden right now: named, never lost.
  const hiddenProblems = mutation.error instanceof ApiError
    ? Object.entries(mutation.error.fields ?? {}).filter(([key]) => (KEYS as readonly string[]).includes(key) && !shown.has(key))
      .flatMap(([key, messages]) => (Array.isArray(messages) ? messages : [String(messages)]).map((m) => `${FIELD_LABEL[key] ?? key}: ${m}`))
    : [];

  const select = (key: string, label: string, options: { value: string; label: string }[], none = NOT_CONFIGURED) => (
    <TextField select fullWidth size="small" label={label} value={form[key]} onChange={(e) => set(key)(e.target.value)} slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
      error={!!err(key)} helperText={err(key)}>
      <MenuItem value="">{none}</MenuItem>
      {options.map((o) => <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>)}
    </TextField>
  );
  const number = (key: string, label: string, step: string) => (
    <TextField fullWidth size="small" type="number" label={label} value={form[key]} onChange={(e) => set(key)(e.target.value)}
      slotProps={{ htmlInput: { min: 0, step } }} error={!!err(key)} helperText={err(key) ?? NOT_CONFIGURED + " when empty"} />
  );
  const heading = (t: string) => <Typography variant="subtitle1" component="h3" sx={{ fontWeight: 600 }}>{t}</Typography>;
  const method = form.entitlement_method;

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="policy-draft-title">
      <DialogTitle id="policy-draft-title">
        {creating ? `New draft: ${leaveType.code} policy` : `Edit draft: ${leaveType.code} policy version ${policy.version}`}
      </DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          <Alert severity="info">Every value starts as {NOT_CONFIGURED}. Nothing is filled in for you; a policy can only be activated once its values are configured.</Alert>
          {missing.length > 0 && (
            <Alert severity="warning">
              <strong>Still to configure</strong>
              <ul aria-label="Still to configure" style={{ margin: "4px 0 0", paddingLeft: 20 }}>
                {missing.map(([field, message]) => <li key={field}>{message}</li>)}
              </ul>
            </Alert>
          )}
          <ServerProblems error={mutation.error} skip={[...KEYS]} />
          {hiddenProblems.length > 0 && (
            <Alert severity="error">
              <strong>Not shown with the current choices</strong>
              <ul aria-label="Hidden field problems" style={{ margin: "4px 0 0", paddingLeft: 20 }}>
                {hiddenProblems.map((line) => <li key={line}>{line}</li>)}
              </ul>
              Change the choice that hides it to see and fix the value; what you entered is kept.
            </Alert>
          )}

          {heading("Weekend and holiday consumption")}
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2} useFlexGap sx={{ flexWrap: "wrap" }}>
            <Stack sx={{ flex: "1 1 220px" }}>{select("weekly_off_consumption", "Weekly offs", CONSUMPTION_OPTIONS)}</Stack>
            <Stack sx={{ flex: "1 1 220px" }}>{select("public_holiday_consumption", "Public holidays", CONSUMPTION_OPTIONS)}</Stack>
            <Stack sx={{ flex: "1 1 220px" }}>{select("non_working_saturday_consumption", "Non-working Saturdays", CONSUMPTION_OPTIONS)}</Stack>
            <Stack sx={{ flex: "1 1 220px" }}>{select("special_working_day_consumption", "Special working days", CONSUMPTION_OPTIONS)}</Stack>
          </Stack>

          {heading("Notice")}
          {number("notice_days", "Notice days", "1")}

          {heading("Emergency retrospective window")}
          {number("emergency_window_days", "Emergency window days", "1")}

          {balance ? (
            <>
              {heading("Entitlement")}
              {select("entitlement_method", "Entitlement method", ENTITLEMENT_OPTIONS)}
              {method === "ANNUAL_UPFRONT" && number("annual_credit_days", "Annual credit days", "0.5")}
              {method === "MONTHLY_ACCRUAL" && number("monthly_accrual_days", "Monthly accrual days", "0.5")}
              {method === "MANUAL_VERIFIED" && <Typography variant="body2" color="text.secondary">Manual, verified credit has no number to configure here.</Typography>}

              {heading("Carry-forward")}
              {select("carry_forward_allowed", "Carry-forward allowed", [{ value: "true", label: "Yes" }, { value: "false", label: "No" }])}
              {shown.has("carry_forward_limit_days") && number("carry_forward_limit_days", "Carry-forward limit days", "0.5")}
              {shown.has("carry_forward_expiry_months") && number("carry_forward_expiry_months", "Carry-forward expiry months", "1")}
              {select("lapse_rule", "Lapse rule", LAPSE_OPTIONS)}
            </>
          ) : (
            <>
              {heading("Entitlement and carry-forward")}
              <Alert severity="info">Leave without pay never generates a paid balance, so it has no entitlement or carry-forward.</Alert>
              <Typography variant="body2">
                <strong>Carry-forward:</strong> Not Applicable
              </Typography>
            </>
          )}

          {heading("Effective dates and note")}
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField fullWidth size="small" type="date" label="Effective from" value={form.effective_from}
              onChange={(e) => set("effective_from")(e.target.value)} slotProps={{ inputLabel: { shrink: true } }}
              error={!!err("effective_from")} helperText={err("effective_from")} />
            <TextField fullWidth size="small" type="date" label="Effective to" value={form.effective_to}
              onChange={(e) => set("effective_to")(e.target.value)} slotProps={{ inputLabel: { shrink: true } }}
              error={!!err("effective_to")} helperText={err("effective_to") ?? "Leave empty for no end date"} />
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
