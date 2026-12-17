/** P2 (27 Oct 2026): Admin -> Verification rules. Who verifies which business, inside each
 * category's protected department (Operations: SIP, Lumpsum, Other, KYC; Insurance; Loan).
 * Every change needs a reason and is audited; the server decides and enforces everything
 * (permissions, eligibility, the "never leave a category without a verifier" guard). */
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, List, ListItem, ListItemText, MenuItem, Radio, RadioGroup, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { verificationApi } from "../../api/endpoints";
import type { VerificationAssignment, VerificationMode, VerificationRule } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { SummaryTiles } from "../../components/SummaryTiles";
import { IntakeStaffingNotice } from "../crm/IntakePanels";
import { InsuranceWorkOversight } from "../insurance/InsuranceWorkOversight";

const KEY = ["verification-rules"];
const MODE_LABEL: Record<VerificationMode, string> = {
  DEPARTMENT: "Every eligible member of the department",
  ASSIGNED: "Only the assigned members",
};
const ACTION_LABEL: Record<string, string> = {
  "verification.rule_mode_changed": "Rule changed",
  "verification.assignment_added": "Verifier assigned",
  "verification.assignment_removed": "Verifier removed",
};
const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

export function VerificationRulesPage() {
  const [tab, setTab] = useState<"rules" | "history">("rules");
  const [editing, setEditing] = useState<string | null>(null);
  const rules = useQuery({ queryKey: KEY, queryFn: verificationApi.rules });
  const history = useQuery({ queryKey: [...KEY, "history"], queryFn: verificationApi.history, enabled: tab === "history" });
  const selected = rules.data?.find((r) => r.category === editing) ?? null;
  const all = rules.data;
  const count = (keep: (r: VerificationRule) => boolean) => (all ? all.filter(keep).length : undefined);

  const columns: Column<VerificationRule>[] = [
    { key: "category", header: "Verification", render: (r) => r.label },
    { key: "scope", header: "Protected department", render: (r) => r.protected_departments.map((d) => d.name).join(", ") || "—" },
    { key: "mode", header: "Who verifies", render: (r) => <Chip size="small" variant={r.mode === "ASSIGNED" ? "filled" : "outlined"} label={MODE_LABEL[r.mode]} /> },
    { key: "verifiers", header: "Eligible verifiers now", render: (r) => r.current_verifiers.length === 0
      ? <Typography variant="body2" color="error">None</Typography>
      : `${r.current_verifiers.length}: ${r.current_verifiers.slice(0, 3).map((v) => v.name).join(", ")}${r.current_verifiers.length > 3 ? "…" : ""}` },
    { key: "updated", header: "Last change", render: (r) => r.updated_at ? <><DateTimeText value={r.updated_at} />{r.updated_by && ` · ${r.updated_by}`}</> : "Default (never changed)" },
    { key: "actions", header: "", render: (r) => <Button size="small" onClick={() => setEditing(r.category)}>Manage</Button> },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Administration · Verification" title="Verification rules"
        subtitle="Choose who verifies each kind of business. Verification never leaves the protected department, nobody verifies their own submission, and Relationship Managers, HR, Boss and Digital Marketing never verify business." />
      {/* P7: summary figures counted from the rules on this page. */}
      <SummaryTiles label="Verification summary" tiles={[
        { label: "Categories", value: all?.length },
        { label: "Whole department", value: count((r) => r.mode === "DEPARTMENT") },
        { label: "Assigned members only", value: count((r) => r.mode === "ASSIGNED") },
        { label: "Without a verifier", value: count((r) => r.current_verifiers.length === 0), attention: true, hint: "Nobody can verify these now" },
      ]} />
      <IntakeStaffingNotice />
      <InsuranceWorkOversight />
      <Tabs value={tab} onChange={(_e, v) => setTab(v)} aria-label="Verification rules views">
        <Tab value="rules" label="Rules" />
        <Tab value="history" label="Change history" />
      </Tabs>
      {tab === "rules" && (<>
        <ApiErrorAlert error={rules.error} />
        <DataTable caption="Verification rules" columns={columns} rows={rules.data ?? []} getRowId={(r) => r.category}
          loading={rules.isFetching} total={rules.data?.length ?? 0} page={0} onPageChange={() => undefined} emptyMessage="No rules found." />
      </>)}
      {tab === "history" && (<>
        <ApiErrorAlert error={history.error} />
        {!history.isLoading && (history.data ?? []).length === 0 && <Alert severity="info">No changes yet: every category uses its department default.</Alert>}
        {(history.data ?? []).length > 0 && (
          <List aria-label="Change history" dense>
            {(history.data ?? []).map((h) => (
              <ListItem key={h.id} disableGutters>
                <ListItemText primary={`${ACTION_LABEL[h.action] ?? h.action} — ${rules.data?.find((r) => r.category === h.category)?.label ?? h.category}`}
                  secondary={<><DateTimeText value={h.occurred_at} />{h.actor && ` · ${h.actor}`}{h.reason && ` · ${h.reason}`}</>} />
              </ListItem>
            ))}
          </List>
        )}
      </>)}
      {selected && <RuleDialog rule={selected} onClose={() => setEditing(null)} />}
    </Stack>
  );
}

function RuleDialog({ rule, onClose }: { rule: VerificationRule; onClose: () => void }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<VerificationMode>(rule.mode);
  const [reason, setReason] = useState("");
  const [employee, setEmployee] = useState("");
  const [removing, setRemoving] = useState<VerificationAssignment | null>(null);
  const candidates = useQuery({ queryKey: [...KEY, rule.category, "candidates"], queryFn: () => verificationApi.candidates(rule.category) });
  const refresh = async () => { setReason(""); setEmployee(""); setRemoving(null); await qc.invalidateQueries({ queryKey: KEY }); };
  const saveMode = useMutation({ mutationFn: () => verificationApi.setMode(rule.category, mode, rule.version, reason), onSuccess: refresh });
  const add = useMutation({ mutationFn: () => verificationApi.addAssignment(rule.category, Number(employee), reason), onSuccess: refresh });
  const remove = useMutation({ mutationFn: () => verificationApi.removeAssignment(removing!.id, reason), onSuccess: refresh });
  const error = saveMode.error ?? add.error ?? remove.error;
  const busy = saveMode.isPending || add.isPending || remove.isPending;
  const reasonOk = reason.trim().length >= 5;
  const reset = () => { saveMode.reset(); add.reset(); remove.reset(); };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="rule-dialog-title">
      <DialogTitle id="rule-dialog-title">{rule.label}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2">Protected department: <strong>{rule.protected_departments.map((d) => d.name).join(", ")}</strong>. A verifier must be an active member of it.</Typography>
          {rule.role_note && <Typography variant="body2" color="text.secondary">{rule.role_note}</Typography>}
          <Alert severity="warning">Changes apply to the next verification immediately. Completed verifications are not changed.</Alert>
          <TextField label="Reason for the change" required value={reason} onChange={(e) => { reset(); setReason(e.target.value); }}
            error={!!fieldErr(error, "reason")} helperText={fieldErr(error, "reason") ?? "At least 5 characters; recorded in the audit log."} />

          <Box component="section" aria-label="Who verifies">
            <Typography variant="subtitle2">Who verifies</Typography>
            <RadioGroup value={mode} onChange={(e) => { reset(); setMode(e.target.value as VerificationMode); }}>
              {(Object.keys(MODE_LABEL) as VerificationMode[]).map((m) => <FormControlLabel key={m} value={m} control={<Radio />} label={MODE_LABEL[m]} />)}
            </RadioGroup>
            <Button size="small" variant="outlined" disabled={busy || mode === rule.mode || !reasonOk} onClick={() => saveMode.mutate()}>Save rule</Button>
          </Box>

          <Box component="section" aria-label="Assigned verifiers">
            <Typography variant="subtitle2">Assigned verifiers {rule.mode === "DEPARTMENT" && <Typography component="span" variant="caption" color="text.secondary">(used when the rule is "only the assigned members")</Typography>}</Typography>
            {rule.assignments.length === 0 && <Typography variant="body2" color="text.secondary">Nobody is assigned.</Typography>}
            <List dense>
              {rule.assignments.map((a) => (
                <ListItem key={a.id} disableGutters secondaryAction={<Button size="small" color="warning" disabled={busy} onClick={() => { reset(); setRemoving(a); }}>Remove</Button>}>
                  <ListItemText primary={<>{a.name} {!a.eligible && <Chip size="small" color="error" label="Not eligible" />}</>}
                    secondary={a.eligible ? `Assigned ${new Date(a.added_at).toLocaleDateString("en-IN")} — ${a.added_reason}` : a.ineligible_reason} />
                </ListItem>
              ))}
            </List>
            {removing && (
              <Alert severity="warning" action={<Stack direction="row" spacing={1}>
                <Button size="small" onClick={() => setRemoving(null)}>Cancel</Button>
                <Button size="small" color="warning" disabled={busy || !reasonOk} onClick={() => remove.mutate()}>Confirm removal</Button>
              </Stack>}>
                Remove {removing.name}? Enter the reason above first.
              </Alert>
            )}
            <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ mt: 1 }}>
              <TextField select label="Add a verifier" value={employee} onChange={(e) => { reset(); setEmployee(e.target.value); }} sx={{ minWidth: 240 }}
                helperText={candidates.data && candidates.data.length === 0 ? "No other eligible member of the department." : undefined}
                error={!!fieldErr(error, "employee")}>
                {(candidates.data ?? []).map((c) => <MenuItem key={c.employee} value={String(c.employee)}>{c.name} ({c.department})</MenuItem>)}
              </TextField>
              <Button variant="outlined" disabled={busy || !employee || !reasonOk} onClick={() => add.mutate()}>Assign</Button>
            </Stack>
            {fieldErr(error, "employee") && <Typography variant="caption" color="error">{fieldErr(error, "employee")}</Typography>}
          </Box>
          <ApiErrorAlert error={error instanceof ApiError && (error.fields?.reason || error.fields?.employee) ? null : error} />
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}
