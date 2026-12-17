import { Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import { PERM, type IapRow, type IapSessionRow } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { istToday } from "../../app/businessDate";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { ScheduleIapDialog, ScheduledIapsPanel } from "./ScheduledIaps";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

// N5: a session dialog may file the one correction of a session HR rejected.
type Open = { kind: "new" } | { kind: "step"; iap: IapRow } | { kind: "session"; iap: IapRow; corrects?: IapSessionRow } | null;

/** N5 (27 Oct 2026): HR's decision on a session's evidence, as the RM sees it. */
function decisionText(s: IapSessionRow): string {
  if (s.decision === "VERIFIED") return " · verified by HR";
  if (s.decision === "REJECTED") return ` · rejected by HR: ${s.decision_reason ?? ""}${s.corrected_by ? " (corrected)" : ""}`;
  return "";
}

/** Investor Awareness Programmes (R12). An RM tracks each organisation through the steps and files
 * each delivered session with its attendance and lead-list evidence. A session counts for the KPI
 * only with at least the configured number of attendees and when filed in time. */
export function IapPage() {
  const qc = useQueryClient();
  const { hasPerm } = useAuth();
  const worker = hasPerm(PERM.workOwnActivities);
  const options = useQuery({ queryKey: ["crm-options"], queryFn: crmApi.options });
  const list = useQuery({ queryKey: ["crm-iaps"], queryFn: () => crmApi.iaps(1) });
  const [open, setOpen] = useState<Open>(null);
  // P4 (27 Oct 2026): planned sessions live on their own tab; filed sessions stay below.
  const [tab, setTab] = useState<"engagements" | "scheduled">("engagements");
  const [scheduling, setScheduling] = useState<IapRow | null>(null);
  const [iapForm, setIapForm] = useState({ company: "", iap_type: "OTHER", contact_name: "", contact_mobile: "", staff_strength: "" });
  const [step, setStep] = useState({ step: "", note: "" });
  const [session, setSession] = useState({ held_on: istToday(), attendee_count: "", attendance_evidence_ref: "", lead_list_evidence_ref: "", notes: "" });
  const done = async () => { setOpen(null); await qc.invalidateQueries({ queryKey: ["crm-iaps"] }); };
  const save = useMutation({
    mutationFn: async () => {
      if (open?.kind === "new") {
        return crmApi.createIap({ company: iapForm.company, iap_type: iapForm.iap_type, contact_name: iapForm.contact_name,
          contact_mobile: iapForm.contact_mobile, staff_strength: iapForm.staff_strength ? Number(iapForm.staff_strength) : null });
      }
      if (open?.kind === "step") return crmApi.advanceIap(open.iap.id, open.iap.version, step.step, step.note);
      if (open?.kind === "session") {
        return crmApi.recordIapSession(open.iap.id, { ...session, attendee_count: Number(session.attendee_count),
          ...(open.corrects ? { corrects: open.corrects.id } : {}) });
      }
      return null;
    },
    onSuccess: done,
  });
  const stepLabel = (v: string) => options.data?.iap_steps.find((s) => s.value === v)?.label ?? v;
  const typeLabel = (v: string) => options.data?.iap_types.find((s) => s.value === v)?.label ?? v;
  const start = (o: Open) => { save.reset(); setOpen(o); };
  const ready = open?.kind === "new" ? !!iapForm.company.trim()
    : open?.kind === "step" ? !!step.step
      // Round 2: both evidence references are required by the server (record_iap_session), so
      // Save stays disabled without them instead of sending a request that would be refused.
      : open?.kind === "session" ? !!session.held_on && /^\d+$/.test(session.attendee_count.trim())
        && !!session.attendance_evidence_ref.trim() && !!session.lead_list_evidence_ref.trim() : false;
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">Investor Awareness Programmes</Typography>
        <Typography color="text.secondary">
          A session counts for the IAP KPI with at least {options.data?.iap_min_attendees ?? "the minimum number of"} attendees and its evidence filed in time.
        </Typography>
      </Box>
      {worker && (
        <Tabs value={tab} onChange={(_e, v) => setTab(v)} aria-label="IAP views">
          <Tab value="engagements" label="Engagements and filed sessions" />
          <Tab value="scheduled" label="Scheduled IAPs" />
        </Tabs>
      )}
      {tab === "scheduled" && worker && <ScheduledIapsPanel />}
      {tab === "engagements" && (<>
      {worker && <Box><Button variant="contained" onClick={() => { setIapForm({ company: "", iap_type: "OTHER", contact_name: "", contact_mobile: "", staff_strength: "" }); start({ kind: "new" }); }}>New IAP</Button></Box>}
      {list.isError && <ApiErrorAlert error={list.error} />}
      {!list.isLoading && (list.data?.results ?? []).length === 0 && <Alert severity="info">No IAPs yet.</Alert>}
      {(list.data?.results ?? []).map((iap) => (
        <Card key={iap.id} variant="outlined" component="section" aria-label={`IAP ${iap.company}`}><CardContent>
          <Typography variant="subtitle1">{iap.company} <Chip size="small" label={stepLabel(iap.current_step)} /> <Chip size="small" variant="outlined" label={typeLabel(iap.iap_type)} /></Typography>
          <Typography variant="body2" color="text.secondary">RM {iap.rm_name}{iap.contact_name && ` · Contact ${iap.contact_name}`}{iap.staff_strength != null && ` · Staff ${iap.staff_strength}`}</Typography>
          {iap.sessions.map((s) => (
            <Stack key={s.id} direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography variant="body2">Session {s.held_on}{s.corrects ? " (correction)" : ""}: {s.attendee_count} attendees · {s.counts_for_kpi ? "counts for the KPI" : "does not count"}{decisionText(s)}</Typography>
              {worker && s.decision === "REJECTED" && !s.corrected_by && (
                <Button size="small" onClick={() => { setSession({ held_on: s.held_on, attendee_count: String(s.attendee_count), attendance_evidence_ref: "", lead_list_evidence_ref: "", notes: "" }); start({ kind: "session", iap, corrects: s }); }}>File correction</Button>
              )}
            </Stack>
          ))}
          {worker && iap.current_step !== "DROPPED" && (
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              <Button size="small" onClick={() => { setStep({ step: "", note: "" }); start({ kind: "step", iap }); }}>Move to step</Button>
              <Button size="small" onClick={() => { setSession({ held_on: istToday(), attendee_count: "", attendance_evidence_ref: "", lead_list_evidence_ref: "", notes: "" }); start({ kind: "session", iap }); }}>Record session</Button>
              <Button size="small" onClick={() => setScheduling(iap)}>Schedule session</Button>
            </Stack>
          )}
        </CardContent></Card>
      ))}
      </>)}
      {scheduling && <ScheduleIapDialog iap={scheduling} onClose={() => setScheduling(null)} />}
      <Dialog open={!!open} onClose={() => setOpen(null)} fullWidth maxWidth="sm">
        <DialogTitle>{open?.kind === "new" ? "New IAP" : open?.kind === "step" ? `Move ${open.iap.company} to a step` : open?.kind === "session" ? (open.corrects ? `Correct the session of ${open.corrects.held_on} for ${open.iap.company}` : `Record a session for ${open.iap.company}`) : ""}</DialogTitle>
        <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
          {open?.kind === "new" && (<>
            <TextField label="Organisation" required value={iapForm.company} onChange={(e) => setIapForm({ ...iapForm, company: e.target.value })} error={!!fieldErr(save.error, "company")} helperText={fieldErr(save.error, "company")} />
            <TextField select label="Type" value={iapForm.iap_type} onChange={(e) => setIapForm({ ...iapForm, iap_type: e.target.value })}>
              {(options.data?.iap_types ?? []).map((t) => <MenuItem key={t.value} value={t.value}>{t.label}</MenuItem>)}
            </TextField>
            <TextField label="Contact name" value={iapForm.contact_name} onChange={(e) => setIapForm({ ...iapForm, contact_name: e.target.value })} />
            <TextField label="Contact mobile" value={iapForm.contact_mobile} onChange={(e) => setIapForm({ ...iapForm, contact_mobile: e.target.value })} />
            <TextField label="Staff strength" value={iapForm.staff_strength} onChange={(e) => setIapForm({ ...iapForm, staff_strength: e.target.value })} inputProps={{ inputMode: "numeric" }} />
          </>)}
          {open?.kind === "step" && (<>
            <TextField select label="Step" required value={step.step} onChange={(e) => setStep({ ...step, step: e.target.value })} error={!!fieldErr(save.error, "step")} helperText={fieldErr(save.error, "step")}>
              {(options.data?.iap_steps ?? []).filter((s) => s.value !== open.iap.current_step).map((s) => <MenuItem key={s.value} value={s.value}>{s.label}</MenuItem>)}
            </TextField>
            <TextField label="Note" value={step.note} onChange={(e) => setStep({ ...step, note: e.target.value })} />
          </>)}
          {open?.kind === "session" && (<>
            {open.corrects && <Alert severity="warning">HR rejected this session: {open.corrects.decision_reason}. File the corrected evidence; the correction replaces the rejected session, once.</Alert>}
            {fieldErr(save.error, "corrects") && <Alert severity="error">{fieldErr(save.error, "corrects")}</Alert>}
            <TextField type="date" label="Held on" required value={session.held_on} onChange={(e) => setSession({ ...session, held_on: e.target.value })} slotProps={{ inputLabel: { shrink: true } }} disabled={!!open.corrects} error={!!fieldErr(save.error, "held_on")} helperText={fieldErr(save.error, "held_on") ?? (open.corrects ? "A correction keeps the session date." : undefined)} />
            <TextField label="Attendees" required value={session.attendee_count} onChange={(e) => setSession({ ...session, attendee_count: e.target.value })} inputProps={{ inputMode: "numeric" }} error={!!fieldErr(save.error, "attendee_count")} helperText={fieldErr(save.error, "attendee_count")} />
            <TextField label="Attendance evidence (sheet / photo reference)" required value={session.attendance_evidence_ref} onChange={(e) => setSession({ ...session, attendance_evidence_ref: e.target.value })} error={!!fieldErr(save.error, "attendance_evidence_ref")} helperText={fieldErr(save.error, "attendance_evidence_ref")} />
            <TextField label="Lead list evidence (reference)" required value={session.lead_list_evidence_ref} onChange={(e) => setSession({ ...session, lead_list_evidence_ref: e.target.value })} error={!!fieldErr(save.error, "lead_list_evidence_ref")} helperText={fieldErr(save.error, "lead_list_evidence_ref")} />
            <TextField label="Notes" multiline value={session.notes} onChange={(e) => setSession({ ...session, notes: e.target.value })} />
          </>)}
          <ApiErrorAlert error={save.error} />
        </Stack></DialogContent>
        <DialogActions><Button onClick={() => setOpen(null)}>Cancel</Button>
          <Button variant="contained" disabled={!ready || save.isPending} onClick={() => save.mutate()}>Save</Button></DialogActions>
      </Dialog>
    </Stack>
  );
}
