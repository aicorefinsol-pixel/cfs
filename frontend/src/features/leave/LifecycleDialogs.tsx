/** Leave policy / leave year lifecycle pieces shared by both tabs: reason dialogs (activate, discard,
 * end-date, retire), the audit history dialog and the "which version applies on a date" preview.
 * The server decides every action; a failure is shown as the server's message plus its field
 * problems (e.g. the missing values of an incomplete configuration) and nothing is reported as done. */
import {
  Alert, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  List, ListItem, ListItemText, Stack, TextField, Typography,
} from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { fieldError, problemLines, useHistory, useLeaveMutation, useResolve, type Kind, type VersionStatus } from "./api";
import { actionLabel, NOT_CONFIGURED, STATUS_COLOR, STATUS_LABEL } from "./labels";

export function StatusChip({ status }: { status: VersionStatus }) {
  return <Chip size="small" label={STATUS_LABEL[status] ?? status} color={STATUS_COLOR[status] ?? "default"} />;
}

export function LifecycleNote({ v }: { v: { activated_by_name?: string | null; activated_at?: string | null; retired_by_name?: string | null; retired_at?: string | null; retirement_reason?: string } }) {
  return (
    <>
      {v.activated_at && <div>Activated <DateTimeText value={v.activated_at} />{v.activated_by_name && ` by ${v.activated_by_name}`}</div>}
      {v.retired_at && <div>Retired <DateTimeText value={v.retired_at} />{v.retired_by_name && ` by ${v.retired_by_name}`}{v.retirement_reason && `: ${v.retirement_reason}`}</div>}
      {!v.activated_at && !v.retired_at && "—"}
    </>
  );
}

/** The server's message and every field problem it returned, one line each. */
export function ServerProblems({ error, skip = [] }: { error: unknown; skip?: string[] }) {
  if (!error) return null;
  const lines = problemLines(error, skip);
  return (
    <>
      <ApiErrorAlert error={error} />
      {lines.length > 0 && (
        <ul aria-label="Problems" style={{ margin: "0 0 16px", paddingLeft: 20 }}>
          {lines.map((line, i) => <li key={`${i}-${line}`}>{line}</li>)}
        </ul>
      )}
    </>
  );
}

/** A required reason (and optionally an end date) for one lifecycle action. */
export function ReasonDialog({
  open, title, confirmLabel, color = "primary", intro, withDate = false, dateLabel = "Last effective day", run, onClose,
}: {
  open: boolean; title: string; confirmLabel: string; color?: "primary" | "error" | "warning";
  intro?: string; withDate?: boolean; dateLabel?: string;
  run: (reason: string, date: string) => Promise<unknown>; onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [date, setDate] = useState("");
  const mutation = useLeaveMutation<void, unknown>(() => run(reason.trim(), date), () => { setReason(""); setDate(""); onClose(); });
  const close = () => { mutation.reset(); onClose(); };
  const ready = reason.trim() !== "" && (!withDate || date !== "");
  return (
    <Dialog open={open} onClose={close} fullWidth maxWidth="sm" aria-labelledby="leave-reason-title">
      <DialogTitle id="leave-reason-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {intro && <DialogContentText>{intro}</DialogContentText>}
          <ServerProblems error={mutation.error} skip={["reason", ...(withDate ? ["effective_to"] : [])]} />
          {withDate && (
            <TextField label={dateLabel} type="date" value={date} onChange={(e) => setDate(e.target.value)}
              slotProps={{ inputLabel: { shrink: true } }} error={!!fieldError(mutation.error, "effective_to")}
              helperText={fieldError(mutation.error, "effective_to")} required />
          )}
          <TextField label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} multiline minRows={2} required
            error={!!fieldError(mutation.error, "reason")} helperText={fieldError(mutation.error, "reason")} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>Cancel</Button>
        <Button variant="contained" color={color} disabled={!ready || mutation.isPending} onClick={() => mutation.mutate()}>
          {confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

const short = (v: unknown) => (v === null || v === undefined || v === "" ? "" : typeof v === "string" ? v : JSON.stringify(v));

/** The audit entries of one version (who did what, when, and the values that changed). */
export function HistoryDialog({ kind, id, title, onClose }: { kind: Kind; id: number | null; title: string; onClose: () => void }) {
  const history = useHistory(kind, id);
  const entries = history.data ?? [];
  return (
    <Dialog open={id !== null} onClose={onClose} fullWidth maxWidth="md" aria-labelledby="leave-history-title">
      <DialogTitle id="leave-history-title">{title}</DialogTitle>
      <DialogContent>
        <ApiErrorAlert error={history.error} />
        {history.isLoading && <CircularProgress size={20} aria-label="Loading history" />}
        {!history.isLoading && !history.error && entries.length === 0 && <Alert severity="info">No history entries yet.</Alert>}
        <List aria-label="History entries" dense>
          {entries.map((h) => (
            <ListItem key={h.id} disableGutters alignItems="flex-start">
              <ListItemText
                primary={actionLabel(h.action)}
                secondary={<>
                  <DateTimeText value={h.occurred_at} />{h.actor && ` · ${h.actor}`}
                  {short(h.old_value) && <><br />Before: {short(h.old_value)}</>}
                  {short(h.new_value) && <><br />After: {short(h.new_value)}</>}
                </>}
              />
            </ListItem>
          ))}
        </List>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

/** "Which version applies on [date]": asks the server and shows its answer. UNCONFIGURED is shown
 * plainly as "Not configured" (a warning, never a success); CONFLICT is an error. */
export function ResolvePreview<T extends { version: number }>({ kind, leaveType }: { kind: Kind; leaveType?: string }) {
  const [draft, setDraft] = useState("");
  const [asked, setAsked] = useState("");
  const result = useResolve<T>(kind, asked, leaveType);
  const data = result.data;
  return (
    <Stack spacing={1} aria-label="Which version applies">
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} alignItems={{ sm: "center" }}>
        <TextField size="small" type="date" label="Which version applies on" value={draft}
          onChange={(e) => setDraft(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
        <Button variant="outlined" size="small" disabled={draft === ""} onClick={() => setAsked(draft)}>Check</Button>
      </Stack>
      <ApiErrorAlert error={result.error} />
      {data?.state === "CONFIGURED" && (
        <Alert severity="success">Version {data.version?.version} applies. {data.message}</Alert>
      )}
      {data?.state === "UNCONFIGURED" && (
        <Alert severity="warning"><strong>{NOT_CONFIGURED}</strong>{data.message && <Typography component="span"> {data.message}</Typography>}</Alert>
      )}
      {data?.state === "CONFLICT" && <Alert severity="error">Conflict: {data.message}</Alert>}
    </Stack>
  );
}
