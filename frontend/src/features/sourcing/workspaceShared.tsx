/** Small shared pieces of the interactive prospect page. */
import {
  Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField,
} from "@mui/material";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";

/** <input type="datetime-local"> value ("2026-12-05T14:30") -> ISO timestamp the server stores. */
export function localToIso(value: string): string {
  return new Date(value).toISOString();
}

/** ISO timestamp -> the value a datetime-local input expects, in the browser's local time. */
export function isoToLocal(value: string): string {
  const d = new Date(value);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function nowLocal(): string {
  return isoToLocal(new Date().toISOString());
}

export const STATUS_COLOR: Record<string, "default" | "success" | "warning" | "error" | "info"> = {
  SUBMITTED: "info", ASSIGNED: "info", IN_PROGRESS: "warning", COMPLETED: "success",
  CANCELLED: "default", FAILED: "error", NOT_INTERESTED: "default",
};

/** A reason is mandatory for every closing / correcting action. */
export function ReasonDialog({ title, label, confirm, pending, error, onConfirm, onClose, color = "primary", extra }: {
  title: string; label: string; confirm: string; pending: boolean; error: unknown;
  onConfirm: (reason: string, extra?: string) => void; onClose: () => void;
  color?: "primary" | "error" | "warning";
  extra?: { label: string; type: "datetime-local" };
}) {
  const [reason, setReason] = useState("");
  const [when, setWhen] = useState("");
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="reason-title">
      <DialogTitle id="reason-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {extra && (
            <TextField size="small" type={extra.type} label={extra.label} value={when} slotProps={{ inputLabel: { shrink: true } }}
              onChange={(e) => setWhen(e.target.value)} />
          )}
          <TextField size="small" required multiline minRows={2} label={label} value={reason} onChange={(e) => setReason(e.target.value)} />
          <ApiErrorAlert error={error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color={color} disabled={pending || !reason.trim() || (!!extra && !when)}
          onClick={() => onConfirm(reason.trim(), when)}>{confirm}</Button>
      </DialogActions>
    </Dialog>
  );
}
