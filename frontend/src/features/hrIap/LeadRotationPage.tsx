import {
  Alert, Box, Button, Checkbox, Chip, FormControlLabel, Link, Paper, Stack, Tab, Table, TableBody, TableCell,
  TableHead, TableRow, Tabs, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { LeadImportPage } from "../leads/LeadImportPage";
import { hrIapApi } from "./api";
import { EVIDENCE_LABEL, STATUS_LABEL, type IapEvent, type RotationPreview, type RotationResult } from "./types";

function RotationPanel({ event, onDone }: { event: IapEvent; onDone: () => void }) {
  const qc = useQueryClient();
  const detail = useQuery({ queryKey: ["hriap-event", String(event.id)], queryFn: () => hrIapApi.event(event.id) });
  const rms = useQuery({ queryKey: ["hriap-dm-rms"], queryFn: hrIapApi.rms });
  const [selected, setSelected] = useState<number[]>([]);
  const [preview, setPreview] = useState<RotationPreview | null>(null);
  const [result, setResult] = useState<RotationResult | null>(null);
  const accept = useMutation({ mutationFn: () => hrIapApi.accept(event.id), onSuccess: () => qc.invalidateQueries({ queryKey: ["hriap-handovers"] }) });
  const prev = useMutation({ mutationFn: () => hrIapApi.preview(event.id, selected), onSuccess: setPreview });
  const commit = useMutation({
    mutationFn: () => hrIapApi.commit(event.id, selected, preview!.token),
    onSuccess: async (r) => { setResult(r); await qc.invalidateQueries({ queryKey: ["hriap-handovers"] }); onDone(); },
  });
  const done = event.status === "ASSIGNED" || event.status === "COMPLETED";
  const toggle = (id: number) => { setPreview(null); setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id])); };
  return (
    <Paper sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="h3" component="h2">{event.org_name}: {STATUS_LABEL[event.status]}</Typography>
        <ApiErrorAlert error={accept.error ?? prev.error ?? commit.error} />
        <Stack direction="row" spacing={2}>
          {(detail.data?.evidence ?? []).map((ev) => (
            <Link key={ev.id} href={hrIapApi.evidenceUrl(ev.id)}>{EVIDENCE_LABEL[ev.kind]}: {ev.original_filename}</Link>
          ))}
        </Stack>
        {detail.data?.participants_summary && (
          <Typography>{detail.data.participants_summary.total} participants · {detail.data.participants_summary.qualified} qualified (ICP fit and consent) · {detail.data.participants_summary.no_consent} without consent (never contacted or assigned) · {detail.data.participants_summary.invalid} invalid rows</Typography>
        )}
        {event.status === "HANDED_OVER" && <Box><Button variant="outlined" onClick={() => accept.mutate()}>Mark register received (rotation pending)</Button></Box>}
        {!done && (
          <>
            <Typography variant="subtitle2">Select the Relationship Managers who receive leads (active RMs only)</Typography>
            <Stack direction="row" sx={{ flexWrap: "wrap" }}>
              {(rms.data ?? []).map((r) => (
                <FormControlLabel key={r.id} label={r.name} control={<Checkbox checked={selected.includes(r.id)} onChange={() => toggle(r.id)} />} />
              ))}
            </Stack>
            <Box><Button variant="contained" disabled={selected.length === 0 || prev.isPending} onClick={() => prev.mutate()}>Preview rotation</Button></Box>
          </>
        )}
        {preview && !done && (
          <Stack spacing={1}>
            <Typography variant="subtitle2">Validation: {Object.entries(preview.counts).map(([k, v]) => `${k.replace("_", " ").toLowerCase()} ${v}`).join(" · ")}</Typography>
            <Typography variant="subtitle2">Leads per RM: {preview.per_rm.map((r) => `${r.rm_name} ${r.count}`).join(" · ")}</Typography>
            <Table size="small" aria-label="Assignment sequence">
              <TableHead><TableRow><TableCell>#</TableCell><TableCell>Participant</TableCell><TableCell>Lead</TableCell><TableCell>RM</TableCell></TableRow></TableHead>
              <TableBody>
                {preview.sequence.map((s) => (
                  <TableRow key={s.sequence}><TableCell>{s.sequence}</TableCell><TableCell>{s.name}</TableCell><TableCell>{s.kind === "NEW_LEAD" ? "New lead" : "Existing unassigned lead"}</TableCell><TableCell>{s.rm_name}</TableCell></TableRow>
                ))}
              </TableBody>
            </Table>
            {preview.rows.filter((r) => r.error || r.class === "EXISTING_KEPT").map((r) => (
              <Alert key={r.row_no} severity="warning">Row {r.row_no} ({r.name || "no name"}): {r.error || "Phone already belongs to an assigned lead; it is linked and left unchanged."}</Alert>
            ))}
            <Box><Button variant="contained" color="primary" disabled={commit.isPending} onClick={() => commit.mutate()}>Confirm rotation</Button></Box>
          </Stack>
        )}
        {result && (
          <Alert severity="success">
            Assigned {result.assigned} leads: {Object.entries(result.per_rm).map(([n, c]) => `${n} ${c}`).join(" · ")}. RMs see them in their Leads workspace.
          </Alert>
        )}
      </Stack>
    </Paper>
  );
}

/** Digital Marketing "Lead Rotation": HR IAP handovers (evidence, preview, rotation) and the DME
 * schedule of upcoming HR IAPs, plus the general lead import that was here before. */
export function LeadRotationPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState(0);
  const handovers = useQuery({ queryKey: ["hriap-handovers"], queryFn: hrIapApi.handovers });
  const schedule = useQuery({ queryKey: ["hriap-dm-schedule"], queryFn: hrIapApi.dmSchedule });
  const [open, setOpen] = useState<IapEvent | null>(null);
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Lead Rotation</Typography>
      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="Lead Rotation">
        <Tab label="HR IAP handovers" /><Tab label="Upcoming HR IAPs" /><Tab label="General lead import" />
      </Tabs>
      {tab === 0 && (
        <Stack spacing={2}>
          <ApiErrorAlert error={handovers.error} />
          <Table size="small" aria-label="HR IAP handovers">
            <TableHead><TableRow><TableCell>Organisation</TableCell><TableCell>Event date</TableCell><TableCell>Submitted</TableCell><TableCell>Status</TableCell><TableCell /></TableRow></TableHead>
            <TableBody>
              {(handovers.data ?? []).map((e) => (
                <TableRow key={e.id}>
                  <TableCell>{e.org_name}</TableCell><TableCell>{e.actual_date}</TableCell>
                  <TableCell>{e.handed_over_at ? new Date(e.handed_over_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) : "—"}</TableCell>
                  <TableCell><Chip size="small" label={STATUS_LABEL[e.status]} /></TableCell>
                  <TableCell><Button size="small" onClick={() => setOpen(e)}>Open</Button></TableCell>
                </TableRow>
              ))}
              {handovers.data?.length === 0 && <TableRow><TableCell colSpan={5}>No HR IAP handovers yet.</TableCell></TableRow>}
            </TableBody>
          </Table>
          {open && <RotationPanel event={open} onDone={() => void qc.invalidateQueries({ queryKey: ["hriap-handovers"] })} />}
        </Stack>
      )}
      {tab === 1 && (
        <Table size="small" aria-label="Upcoming HR IAPs">
          <TableHead><TableRow><TableCell>Date</TableCell><TableCell>Organisation</TableCell><TableCell>Topic</TableCell><TableCell>Venue</TableCell><TableCell>HR owner</TableCell><TableCell>Pamphlet task</TableCell></TableRow></TableHead>
          <TableBody>
            {(schedule.data ?? []).map((s) => (
              <TableRow key={s.event_id}>
                <TableCell>{s.event_date} {s.start_time?.slice(0, 5)}–{s.end_time?.slice(0, 5)}</TableCell><TableCell>{s.org_name}</TableCell>
                <TableCell>{s.title}</TableCell><TableCell>{s.venue}</TableCell><TableCell>{s.hr_owner}</TableCell><TableCell>{s.task_reference ?? "—"}</TableCell>
              </TableRow>
            ))}
            {schedule.data?.length === 0 && <TableRow><TableCell colSpan={6}>No upcoming HR IAPs.</TableCell></TableRow>}
          </TableBody>
        </Table>
      )}
      {tab === 2 && <LeadImportPage />}
    </Stack>
  );
}
