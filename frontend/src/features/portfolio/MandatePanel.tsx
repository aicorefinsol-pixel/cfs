/** Portfolio Package 3: mandate tasks of one product-change task. Sending/Submission, Verification/Registration and
 * Execution/Activation are three SEPARATE stages, each with its own status and its own action; none of them is
 * merged into the product-change status. */
import { Box, Button, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { portfolioChangesApi, type MandateStageName, type MandateTask, type PortfolioTask } from "./changesApi";
import { changesKeys } from "./changesQueries";

const STAGES: { name: MandateStageName; label: string; action: string; done: (m: MandateTask) => boolean; status: (m: MandateTask) => string;
  info: (m: MandateTask) => { by: string | null; at: string | null; reference: string } }[] = [
  { name: "send", label: "Sending / Submission", action: "Mark sent", done: (m) => m.submission.status === "SENT",
    status: (m) => (m.submission.status === "SENT" ? "Sent" : "Not sent"), info: (m) => m.submission },
  { name: "register", label: "Verification / Registration", action: "Mark registered", done: (m) => m.registration.status === "REGISTERED",
    status: (m) => (m.registration.status === "REGISTERED" ? "Registered" : "Pending"), info: (m) => m.registration },
  { name: "activate", label: "Execution / Activation", action: "Mark activated", done: (m) => m.activation.status === "ACTIVATED",
    status: (m) => (m.activation.status === "ACTIVATED" ? "Activated" : "Not activated"), info: (m) => m.activation },
];

function StageRow({ mandate, stage }: { mandate: MandateTask; stage: (typeof STAGES)[number] }) {
  const qc = useQueryClient();
  const [reference, setReference] = useState("");
  const [missing, setMissing] = useState(false);
  const run = useMutation({
    mutationFn: () => portfolioChangesApi.mandateStage(mandate.id, stage.name, { version: mandate.version, reference: reference.trim() }),
    onSuccess: () => { setReference(""); return qc.invalidateQueries({ queryKey: changesKeys.task(mandate.task_id) }); },
  });
  const info = stage.info(mandate);
  const done = stage.done(mandate);
  return (
    <TableRow aria-label={`${stage.label} stage`}>
      <TableCell>{stage.label}</TableCell>
      <TableCell>{stage.status(mandate)}</TableCell>
      <TableCell>{done ? `${info.by ?? ""} ${info.at ?? ""} ${info.reference ? `· ${info.reference}` : ""}` : "—"}</TableCell>
      <TableCell>
        {!done && mandate.can_act && (
          <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
            <TextField size="small" label={`${stage.label} reference`} value={reference} error={missing && !reference.trim()}
              helperText={missing && !reference.trim() ? "Reference is required." : undefined} onChange={(e) => setReference(e.target.value)} />
            <Button variant="outlined" disabled={run.isPending}
              onClick={() => { if (!reference.trim()) setMissing(true); else run.mutate(); }}>{stage.action}</Button>
          </Stack>
        )}
        <ApiErrorAlert error={run.error} />
      </TableCell>
    </TableRow>
  );
}

function CreateMandate({ task }: { task: PortfolioTask }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [missing, setMissing] = useState(false);
  const create = useMutation({
    mutationFn: () => portfolioChangesApi.createMandate(task.id, note.trim()),
    onSuccess: () => { setNote(""); return qc.invalidateQueries({ queryKey: changesKeys.task(task.id) }); },
  });
  return (
    <Stack spacing={1}>
      <TextField size="small" label="Requirement note" value={note} onChange={(e) => setNote(e.target.value)} error={missing && !note.trim()}
        helperText={missing && !note.trim() ? "Describe what the mandate needs." : undefined} multiline minRows={2} />
      <ApiErrorAlert error={create.error} />
      <Button variant="contained" sx={{ alignSelf: "flex-start" }} disabled={create.isPending}
        onClick={() => { if (!note.trim()) setMissing(true); else create.mutate(); }}>Create Mandate task</Button>
    </Stack>
  );
}

export function MandatePanel({ task, canCreate }: { task: PortfolioTask; canCreate: boolean }) {
  return (
    <Box component="section" aria-label="Mandate tasks">
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Mandate tasks</Typography>
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
        Sending, verification and activation are tracked on their own; they never change the product-change status.
      </Typography>
      <Stack spacing={2}>
        {task.mandate_tasks.length === 0 && <Typography variant="body2" color="text.secondary">No mandate tasks yet.</Typography>}
        {task.mandate_tasks.map((m) => (
          <Box key={m.id} component="section" aria-label={`Mandate task ${m.id}`} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 1.5 }}>
            <Typography variant="body2" sx={{ mb: 1 }}><strong>Requirement:</strong> {m.requirement_note}</Typography>
            <Table size="small" aria-label={`Mandate task ${m.id} stages`}>
              <TableHead><TableRow><TableCell>Stage</TableCell><TableCell>Status</TableCell><TableCell>Done by</TableCell><TableCell>Action</TableCell></TableRow></TableHead>
              <TableBody>{STAGES.map((st) => <StageRow key={st.name} mandate={m} stage={st} />)}</TableBody>
            </Table>
          </Box>
        ))}
        {canCreate && <CreateMandate task={task} />}
      </Stack>
    </Box>
  );
}
