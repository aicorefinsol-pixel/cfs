/** Phase 7.5A: add or edit a KPI line of a DRAFT plan (HR). The KPI of an existing line never
 * changes. Points totals and every other rule are checked by the backend (see readiness). */
import {
  Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack, TextField,
} from "@mui/material";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import type { KpiCfgLine, KpiCfgPlanDetail } from "../../api/types";
import { cfgApi, cfgErrors, changed, useCfgMutation, useKpis, useScoringRules } from "./api";

/** Mirrors the backend's minimum (config_services.PLACEHOLDER_APPROVAL_MIN); the backend decides. */
const PLACEHOLDER_APPROVAL_MIN = 10;

export function PlanLineDialog({
  open, plan, line, onClose,
}: { open: boolean; plan: KpiCfgPlanDetail; line: KpiCfgLine | "new" | null; onClose: () => void }) {
  const existing = line && line !== "new" ? line : null;
  const { data: kpis = [] } = useKpis(open);
  const { data: rules = [] } = useScoringRules(open);
  const [kpi, setKpi] = useState("");
  const [weight, setWeight] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [rule, setRule] = useState("");
  const [position, setPosition] = useState("");
  // 18 Oct: the target of a measured line. A policy figure still awaiting confirmation is a
  // PLACEHOLDER, which blocks activation until someone with authority confirms or replaces it.
  const [target, setTarget] = useState("");
  const [basis, setBasis] = useState("PER_MONTH");
  const [placeholder, setPlaceholder] = useState(false);
  const [note, setNote] = useState("");
  // HR H05 line only (typed IAP parameters; a DRAFT plan only, audited by the backend).
  const [minAttendees, setMinAttendees] = useState("");
  const [monthlyIaps, setMonthlyIaps] = useState("");
  // 29 Oct 2026: clearing a placeholder is the business owner's approval of the figure. It needs an
  // explicit confirmation and an approval reason / reference (audited by the backend).
  const [confirmed, setConfirmed] = useState(false);
  const [reference, setReference] = useState("");
  const clearing = !!existing?.target_is_placeholder && !placeholder;
  const referenceOk = reference.trim().length >= PLACEHOLDER_APPROVAL_MIN;
  const targetValues = {
    target_value: target.trim() ? target.trim() : null, target_basis: basis,
    target_is_placeholder: placeholder, target_note: note,
  };
  // Numbers are sent as typed (the backend validates them); an empty position is left out. When
  // editing, only what changed is sent, so an untouched (even meanwhile retired) rule is never resent.
  const values = {
    weight, display_name: displayName, scoring_rule: rule ? Number(rule) : null,
    ...(position.trim() ? { position: position.trim() } : {}),
  };
  const edited = existing
    ? changed({
      weight: existing.weight, display_name: existing.display_name, scoring_rule: existing.scoring_rule?.id ?? null,
      position: String(existing.position),
      target_value: existing.target_value ?? null, target_basis: existing.target_basis || "PER_MONTH",
      target_is_placeholder: !!existing.target_is_placeholder, target_note: existing.target_note ?? "",
    }, { ...values, ...targetValues })
    : { ...values, kpi: Number(kpi), ...(target.trim() ? targetValues : {}) };
  const iap = existing?.iap_params;
  const iapChanges: Record<string, unknown> = {};
  if (iap && minAttendees.trim() !== String(iap.min_attendees ?? "")) iapChanges.iap_min_attendees = Number(minAttendees);
  if (iap && monthlyIaps.trim() !== String(iap.monthly_target ?? "")) iapChanges.iap_monthly_target = Number(monthlyIaps);
  const withIap = { ...edited, ...(iap ? iapChanges : {}) };
  const body = clearing ? { ...withIap, placeholder_approval_reference: reference.trim() } : withIap;
  const save = useCfgMutation(
    () => (existing ? cfgApi.updateLine(existing.id, body) : cfgApi.createLine(plan.id, body)), () => onClose(),
  );
  useEffect(() => {
    if (!open) return;
    setKpi(existing ? String(existing.kpi.id) : "");
    setWeight(existing?.weight ?? "");
    setDisplayName(existing?.display_name ?? "");
    setRule(existing?.scoring_rule ? String(existing.scoring_rule.id) : "");
    setPosition(existing ? String(existing.position) : "");
    setTarget(existing?.target_value ?? "");
    setBasis(existing?.target_basis || "PER_MONTH");
    setPlaceholder(!!existing?.target_is_placeholder);
    setNote(existing?.target_note ?? "");
    setMinAttendees(existing?.iap_params?.min_attendees != null ? String(existing.iap_params.min_attendees) : "");
    setMonthlyIaps(existing?.iap_params?.monthly_target != null ? String(existing.iap_params.monthly_target) : "");
    setConfirmed(false);
    setReference("");
    save.reset();
  }, [open, existing?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const errors = cfgErrors(save.error);
  const used = new Set(plan.lines.map((l) => l.kpi.id));
  const choosable = kpis.filter((k) => k.is_active && !used.has(k.id));
  const missing = (!existing && !kpi) || !weight.trim() || (!!existing && Object.keys(withIap).length === 0)
    || (clearing && (!confirmed || !referenceOk || !target.trim()));
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="line-title">
      <DialogTitle id="line-title">{existing ? `Edit KPI line ${existing.name}` : "Add KPI line"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {save.error instanceof ApiError && Object.keys(errors).length === 0 && <Alert severity="error">{save.error.message}</Alert>}
          {existing ? (
            <TextField size="small" label="KPI" value={existing.kpi.name} disabled helperText="The KPI of a line never changes." />
          ) : (
            <TextField size="small" select label="KPI" value={kpi} onChange={(e) => setKpi(String(e.target.value))}
              error={!!errors.kpi} helperText={errors.kpi ?? "Each KPI appears at most once in a plan."}>
              {choosable.map((k) => <MenuItem key={k.id} value={String(k.id)}>{k.name} ({k.code})</MenuItem>)}
            </TextField>
          )}
          <TextField size="small" label="Points (maximum for this KPI)" value={weight} onChange={(e) => setWeight(e.target.value)}
            inputProps={{ inputMode: "decimal" }} error={!!errors.weight}
            helperText={errors.weight ?? "All lines together must total exactly 10.00 before activation."} />
          <TextField size="small" label="Display name (optional)" value={displayName} onChange={(e) => setDisplayName(e.target.value)}
            error={!!errors.display_name} helperText={errors.display_name ?? "Shown instead of the KPI's name."} />
          <TextField size="small" select label="Benchmark rule" value={rule} onChange={(e) => setRule(String(e.target.value))}
            error={!!errors.scoring_rule} helperText={errors.scoring_rule}>
            <MenuItem value="">Choose later</MenuItem>
            {rules.filter((r) => r.status !== "RETIRED" || String(r.id) === rule).map((r) => (
              <MenuItem key={r.id} value={String(r.id)}>{r.name} ({r.code} v{r.version}, {r.status.toLowerCase()})</MenuItem>
            ))}
          </TextField>
          <TextField size="small" label="Position (optional)" value={position} onChange={(e) => setPosition(e.target.value)}
            inputProps={{ inputMode: "numeric" }} error={!!errors.position} helperText={errors.position} />
          <TextField size="small" label="Target (measured lines)" value={target} onChange={(e) => setTarget(e.target.value)}
            inputProps={{ inputMode: "decimal" }} error={!!errors.target_value}
            helperText={errors.target_value ?? "In the KPI's unit. Needed for system-measured and MIS-entered lines. Percentage KPIs are entered in percentage points: 90 means 90%, 0.9 means 0.9% (nothing is rescaled). Higher is better: above 0; lower is better: 0 or more; at most 100, except meeting-to-closure (R05)."} />
          <TextField size="small" select label="Target basis" value={basis} onChange={(e) => setBasis(String(e.target.value))}
            error={!!errors.target_basis} helperText={errors.target_basis}>
            <MenuItem value="PER_MONTH">Per month</MenuItem>
            <MenuItem value="PER_WORKING_DAY">Per working day (multiplied by the month's working days)</MenuItem>
          </TextField>
          <FormControlLabel
            control={<Checkbox checked={placeholder} onChange={(e) => setPlaceholder(e.target.checked)} />}
            label="Target awaits confirmation (placeholder: blocks activation)" />
          {clearing && (
            <Alert severity="warning" role="group" aria-label="Placeholder approval">
              <Stack spacing={1}>
                <span>
                  Clearing the placeholder records that the business owner approved this target ({target.trim() || "no value"}{" "}
                  {basis === "PER_WORKING_DAY" ? "per working day" : "per month"}). The seeded figure is never approved by default.
                </span>
                <FormControlLabel
                  control={<Checkbox checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />}
                  label="I confirm this target was approved by the business owner" />
                <TextField size="small" label="Approval reason or reference" value={reference} onChange={(e) => setReference(e.target.value)}
                  error={!!errors.placeholder_approval_reference}
                  helperText={errors.placeholder_approval_reference ?? `Who approved it and where (minutes, email, ticket) — at least ${PLACEHOLDER_APPROVAL_MIN} characters. Kept in the audit trail.`} />
              </Stack>
            </Alert>
          )}
          {existing?.iap_params && (
            <>
              <TextField size="small" label="Minimum attendees per IAP" value={minAttendees} onChange={(e) => setMinAttendees(e.target.value)}
                inputProps={{ inputMode: "numeric" }} error={!!errors.iap_min_attendees}
                helperText={errors.iap_min_attendees ?? "An IAP counts for H05 only when actual attendance reaches this number. Applied to each event when its date is confirmed; later changes affect only new events."} />
              <TextField size="small" label="IAPs per month (H05 count)" value={monthlyIaps} onChange={(e) => setMonthlyIaps(e.target.value)}
                inputProps={{ inputMode: "numeric" }} error={!!errors.iap_monthly_target}
                helperText={errors.iap_monthly_target ?? "The last two of this many IAPs are the revenue-share eligibility reference."} />
            </>
          )}
          <TextField size="small" label="Target note (optional)" value={note} onChange={(e) => setNote(e.target.value)}
            error={!!errors.target_note} helperText={errors.target_note ?? "Who approved the figure, or what is still missing."} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={missing || save.isPending} onClick={() => save.mutate()}>Save</Button>
      </DialogActions>
    </Dialog>
  );
}
