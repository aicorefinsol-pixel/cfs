/** Phase 7.5A: add or edit a component of a KPI line in a DRAFT plan (HR). A component counts the
 * tasks of one responsibility, is a manual entry HR scores, is a SYSTEM METRIC measured from
 * operational records (an explicit metric code from the backend's metric catalogue), or is an
 * actual MIS enters with evidence. The backend validates every combination; a draft may leave
 * scope / matching / verification open for task components (activation needs them). */
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import { departmentsApi, responsibilitiesApi } from "../../api/endpoints";
import type { KpiCfgComponent, KpiCfgLine, KpiCfgPlanContext } from "../../api/types";
import { cfgApi, cfgErrors, changed, useCfgMutation, useMetricCatalogue, useScoringRules } from "./api";
import { MANUAL_MATCHES, MEASURED_SOURCES, METRIC_UNIT_LABEL, SOURCE_TYPES, TASK_SCOPES, VERIFICATION_POLICIES } from "./labels";

const MANUAL = "MANUAL_ENTRY";
const METRIC = "METRIC";
const MANUAL_ACTUAL = "MANUAL_ACTUAL";

export function ComponentDialog({
  open, line, component, planContext, onClose,
}: {
  open: boolean; line: KpiCfgLine | null; component: KpiCfgComponent | "new" | null;
  /** Who the plan is for (departments, roles, employees); narrows the Responsibility list. */
  planContext?: KpiCfgPlanContext; onClose: () => void;
}) {
  const existing = component && component !== "new" ? component : null;
  // Dec 2026: the Responsibility list is narrowed to the plan's own department (and, when one employee
  // is configured, that employee's responsibilities). When the plan does not name exactly one department
  // the person chooses a department (and may narrow by owner); the whole company list is never shown.
  const contextDepartments = planContext?.departments ?? [];
  const [department, setDepartment] = useState("");
  const [owner, setOwner] = useState("");
  const [source, setSource] = useState("RESPONSIBILITY_TASKS");
  const [responsibility, setResponsibility] = useState("");
  const [label, setLabel] = useState("");
  const [share, setShare] = useState("1");
  const [scope, setScope] = useState("");
  const [match, setMatch] = useState("");
  const [policy, setPolicy] = useState("");
  const [position, setPosition] = useState("");
  const [metricCode, setMetricCode] = useState("");
  const [target, setTarget] = useState("");
  const [direction, setDirection] = useState("");
  const [rule, setRule] = useState("");
  const { data: catalogue = [], isLoading: catalogueLoading } = useMetricCatalogue(open);
  const manual = source === MANUAL;
  const metric = source === METRIC;
  const measured = MEASURED_SOURCES.includes(source);
  const noTasks = manual || measured;  // no responsibility, scope, matching or verification
  const { data: rules = [] } = useScoringRules(open && measured);
  const picking = open && !noTasks;
  const { data: allDepartments = [] } = useQuery({
    queryKey: ["departments"], queryFn: () => departmentsApi.list(), enabled: picking && contextDepartments.length === 0,
  });
  const departmentOptions = contextDepartments.length > 0 ? contextDepartments : allDepartments;
  // Active, not-deleted responsibilities of the chosen department (the server leaves deleted ones out).
  const { data: ofDepartment = [] } = useQuery({
    queryKey: ["responsibilities", "kra-component", department], enabled: picking && !!department,
    queryFn: () => responsibilitiesApi.list({ department, is_active: true }),
  });
  const { data: ofOwner } = useQuery({
    queryKey: ["responsibilities", "kra-component", department, "owner", owner], enabled: picking && !!department && !!owner,
    queryFn: () => responsibilitiesApi.list({ department, is_active: true, owner }),
  });
  const owners = new Map<number, string>();
  for (const r of ofDepartment) if (r.current_owner) owners.set(r.current_owner.employee.id, r.current_owner.employee.full_name);
  const responsibilities = owner ? (ofOwner ?? []) : ofDepartment;
  const chosenMetric = catalogue.find((m) => m.code === metricCode);
  const unknownMetric = metric && !!metricCode && !catalogueLoading && !chosenMetric;
  const knownSource = SOURCE_TYPES.some(([value]) => value === source);
  // Every source sends a consistent set (the backend refuses mixed ones). Numbers are sent as
  // typed; when editing, only what changed is sent.
  const values = {
    source_type: source,
    responsibility: noTasks || !responsibility ? null : Number(responsibility),
    label,
    contribution_share: share,
    task_scope: noTasks ? "" : scope,
    manual_match: noTasks || scope === "SCHEDULED" ? "" : match,
    verification_policy: noTasks ? "" : policy,
    // Sent for system metrics, and to clear a metric when a component stops being one.
    ...(metric || existing?.metric_code ? { metric_code: metric ? metricCode : "" } : {}),
    ...(position.trim() ? { position: position.trim() } : {}),
    // Optional component target / direction / benchmark (measured children). Sent when set, and always
    // when editing, so a cleared target is cleared on the server (which refuses a benchmark without one).
    ...(existing || target.trim() || direction || rule ? {
      target_value: target.trim() || null, direction, scoring_rule: rule ? Number(rule) : null,
    } : {}),
  };
  const body = existing
    ? changed({
      source_type: existing.source_type, responsibility: existing.responsibility?.id ?? null, label: existing.label,
      contribution_share: existing.contribution_share, task_scope: existing.task_scope, manual_match: existing.manual_match,
      verification_policy: existing.verification_policy, metric_code: existing.metric_code ?? "", position: String(existing.position),
      target_value: existing.target_value ?? null, direction: existing.direction ?? "", scoring_rule: existing.scoring_rule?.id ?? null,
    }, values)
    : values;
  const save = useCfgMutation(
    () => (existing ? cfgApi.updateComponent(existing.id, body) : cfgApi.createComponent((line as KpiCfgLine).id, body)),
    () => onClose(),
  );
  useEffect(() => {
    if (!open) return;
    setSource(existing?.source_type ?? "RESPONSIBILITY_TASKS");
    setResponsibility(existing?.responsibility ? String(existing.responsibility.id) : "");
    setLabel(existing?.label ?? "");
    setShare(existing?.contribution_share ?? "1");
    setScope(existing?.task_scope ?? "");
    setMatch(existing?.manual_match ?? "");
    setPolicy(existing?.verification_policy ?? "");
    setPosition(existing ? String(existing.position) : "");
    setMetricCode(existing?.metric_code ?? "");
    setTarget(existing?.target_value ?? "");
    setDirection(existing?.direction ?? "");
    setRule(existing?.scoring_rule ? String(existing.scoring_rule.id) : "");
    setDepartment(contextDepartments.length === 1 ? String(contextDepartments[0].id) : "");
    setOwner(planContext?.employees.length === 1 ? String(planContext.employees[0].id) : "");
    save.reset();
  }, [open, existing?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const errors = cfgErrors(save.error);
  const missing = (metric ? !metricCode || unknownMetric
    : manual || source === MANUAL_ACTUAL ? !label.trim() : !responsibility)
    || !knownSource || (!!existing && Object.keys(body).length === 0);
  const active = responsibilities.filter((r) => r.is_active && !r.deleted_at);
  // The component's own saved responsibility always stays selectable, whatever the filters say.
  const keep = existing?.responsibility && !active.some((r) => r.id === existing.responsibility?.id) ? existing.responsibility : null;
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="component-title">
      <DialogTitle id="component-title">{existing ? "Edit component" : `Add component to ${line?.name ?? ""}`}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {save.error instanceof ApiError && Object.keys(errors).length === 0 && <Alert severity="error">{save.error.message}</Alert>}
          <TextField size="small" select label="Source" value={source} onChange={(e) => setSource(String(e.target.value))}
            error={!!errors.source_type} helperText={errors.source_type}>
            {SOURCE_TYPES.map(([value, text]) => <MenuItem key={value} value={value}>{text}</MenuItem>)}
            {!knownSource && <MenuItem value={source} disabled>{source} (not supported by this screen)</MenuItem>}
          </TextField>
          {!knownSource && (
            <Alert severity="warning">This component's source ({source}) cannot be edited here. Leave it unchanged.</Alert>
          )}
          {metric && (
            <>
              <TextField size="small" select label="System metric" value={metricCode} onChange={(e) => setMetricCode(String(e.target.value))}
                error={!!errors.metric_code || unknownMetric}
                helperText={errors.metric_code ?? (unknownMetric
                  ? `${metricCode} is not an implemented system metric. Choose one from the list.`
                  : catalogueLoading ? "Loading the metric catalogue…" : "Only metrics the system actually calculates are listed.")}>
                {catalogue.map((m) => (
                  <MenuItem key={m.code} value={m.code}>{m.code} — {m.label}</MenuItem>
                ))}
                {unknownMetric && <MenuItem value={metricCode} disabled>{metricCode} (not implemented)</MenuItem>}
              </TextField>
              {chosenMetric && (
                <Box role="note" aria-label="About this metric" sx={{ p: 1.5, borderRadius: 1, bgcolor: "background.default", border: 1, borderColor: "divider" }}>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>{chosenMetric.label}</Typography>
                  <Typography variant="body2" color="text.secondary">
                    Unit: {METRIC_UNIT_LABEL[chosenMetric.unit] ?? chosenMetric.unit} · Measured per month
                    {chosenMetric.day_measurable === true && " · also shown per day on the RM daily tracker"}
                    {chosenMetric.day_measurable === false && " · month to date only"}
                  </Typography>
                  {chosenMetric.description && <Typography variant="body2" sx={{ mt: 0.5 }}>{chosenMetric.description}</Typography>}
                  {chosenMetric.day_note && <Typography variant="caption" color="text.secondary">Not shown per day: {chosenMetric.day_note}</Typography>}
                  <Typography variant="caption" color="text.secondary" component="p">
                    The target, its basis (per month or per working day) and the direction come from the KPI line, not from the metric.
                  </Typography>
                </Box>
              )}
            </>
          )}
          <TextField size="small" label={manual ? "Name of the manual entry" : source === MANUAL_ACTUAL ? "Name of the actual MIS enters" : "Label (optional)"} value={label}
            onChange={(e) => setLabel(e.target.value)} error={!!errors.label}
            helperText={errors.label ?? (manual ? "HR enters this score during the monthly review."
              : source === MANUAL_ACTUAL ? "MIS enters this actual with evidence; it is judged against the line's target."
                : metric ? "Defaults to the metric's name." : "Shown instead of the responsibility's name.")} />
          {!noTasks && knownSource && (
            <>
              <TextField size="small" select label="Department" value={department}
                onChange={(e) => { setDepartment(String(e.target.value)); setOwner(""); }}
                helperText={contextDepartments.length === 1 ? "This plan belongs to one department." : "Choose the department whose responsibilities to list."}>
                {departmentOptions.map((d) => <MenuItem key={d.id} value={String(d.id)}>{d.name}</MenuItem>)}
              </TextField>
              <TextField size="small" select label="Owner" value={owner} disabled={!department}
                onChange={(e) => setOwner(String(e.target.value))} helperText="Optional: only the responsibilities this person owns.">
                <MenuItem value="">All owners</MenuItem>
                {[...owners].map(([id, name]) => <MenuItem key={id} value={String(id)}>{name}</MenuItem>)}
                {owner && !owners.has(Number(owner)) && (
                  <MenuItem value={owner}>{planContext?.employees.find((e) => String(e.id) === owner)?.full_name ?? `Employee ${owner}`}</MenuItem>
                )}
              </TextField>
              <TextField size="small" select label="Responsibility" value={responsibility}
                onChange={(e) => setResponsibility(String(e.target.value))} error={!!errors.responsibility}
                helperText={errors.responsibility ?? (department ? undefined : "Choose a department first.")}>
                {keep && <MenuItem key={keep.id} value={String(keep.id)}>{keep.name}</MenuItem>}
                {active.map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.name} ({r.department.code})</MenuItem>)}
              </TextField>
              <TextField size="small" select label="Task scope" value={scope} onChange={(e) => setScope(String(e.target.value))}
                error={!!errors.task_scope} helperText={errors.task_scope ?? "Required before activation."}>
                <MenuItem value="">Choose later</MenuItem>
                {TASK_SCOPES.map(([value, text]) => <MenuItem key={value} value={value}>{text}</MenuItem>)}
              </TextField>
              <TextField size="small" select label="Manual task matching" value={scope === "SCHEDULED" ? "" : match}
                disabled={scope === "SCHEDULED"} onChange={(e) => setMatch(String(e.target.value))} error={!!errors.manual_match}
                helperText={errors.manual_match ?? (scope === "SCHEDULED" ? "Scheduled-only components do not match manual tasks." : "Required before activation when manual tasks count.")}>
                <MenuItem value="">Choose later</MenuItem>
                {MANUAL_MATCHES.map(([value, text]) => <MenuItem key={value} value={value}>{text}</MenuItem>)}
              </TextField>
              <TextField size="small" select label="Verification policy" value={policy} onChange={(e) => setPolicy(String(e.target.value))}
                error={!!errors.verification_policy} helperText={errors.verification_policy ?? "Required before activation."}>
                <MenuItem value="">Choose later</MenuItem>
                {VERIFICATION_POLICIES.map(([value, text]) => <MenuItem key={value} value={value}>{text}</MenuItem>)}
              </TextField>
            </>
          )}
          {measured && knownSource && (
            <Stack spacing={2} role="group" aria-label="Component target and benchmark">
              <Typography variant="body2" color="text.secondary">
                Optional. Leave the target blank to judge this component against its line's target. A benchmark (scoring bands) turns the
                achievement into a credit %, and the line then averages the credits by contribution share.
              </Typography>
              <TextField size="small" label="Component target" value={target} onChange={(e) => setTarget(e.target.value)}
                inputProps={{ inputMode: "decimal" }} error={!!errors.target_value} helperText={errors.target_value} />
              <TextField size="small" select label="Direction" value={direction} onChange={(e) => setDirection(String(e.target.value))}
                error={!!errors.direction} helperText={errors.direction ?? "Higher is better unless set to Lower."}>
                <MenuItem value="">Higher is better (default)</MenuItem>
                <MenuItem value="HIGHER">Higher is better</MenuItem>
                <MenuItem value="LOWER">Lower is better</MenuItem>
              </TextField>
              <TextField size="small" select label="Benchmark (scoring bands)" value={rule} onChange={(e) => setRule(String(e.target.value))}
                error={!!errors.scoring_rule} helperText={errors.scoring_rule ?? "Bands are edited under Scoring rules."}>
                <MenuItem value="">None (judge against the target directly)</MenuItem>
                {rules.map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.name} (v{r.version}, {r.status.toLowerCase()})</MenuItem>)}
              </TextField>
            </Stack>
          )}
          <TextField size="small" label="Contribution share" value={share} onChange={(e) => setShare(e.target.value)}
            inputProps={{ inputMode: "decimal" }} error={!!errors.contribution_share}
            helperText={errors.contribution_share ?? "Relative weight within the line (1 = equal)."} />
          <TextField size="small" label="Position (optional)" value={position} onChange={(e) => setPosition(e.target.value)}
            inputProps={{ inputMode: "numeric" }} error={!!errors.position} helperText={errors.position} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={missing || save.isPending} onClick={() => save.mutate()}>Save</Button>
      </DialogActions>
    </Dialog>
  );
}
