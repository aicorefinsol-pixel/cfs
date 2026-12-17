/** One small, server-validated form per lead action. The caller only shows it when the server says the
 * viewer `can_*`; the server re-checks authority, version and stage on submit. */
import { Button, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { leadHubApi } from "./leadHubApi";

export interface Field {
  name: string; label: string; kind?: "text" | "number" | "date" | "datetime" | "select" | "lines" | "multiline" | "check" | "file";
  options?: string[]; required?: boolean;
}

/** Same policy the server enforces (apps/tasks/attachments.py): PDF, PNG, JPG, XLSX or EML, at most 10 MB. */
export const FILE_ACCEPT = ".pdf,.png,.jpg,.jpeg,.xlsx,.eml";
const FILE_EXT = [".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".eml"];
const FILE_MAX = 10 * 1024 * 1024;
export function fileProblem(f: File | undefined, required: boolean): string | null {
  if (!f) return required ? "Attach the file." : null;
  const name = f.name.toLowerCase();
  if (!FILE_EXT.some((e) => name.endsWith(e))) return "Use a PDF, PNG, JPG, XLSX or EML file.";
  if (f.size === 0) return "The file is empty.";
  if (f.size > FILE_MAX) return "The file is larger than 10 MB.";
  return null;
}

function coerce(f: Field, v: string): unknown {
  if (f.kind === "number") return v === "" ? undefined : v;
  if (f.kind === "lines") return v.split("\n").map((x) => x.trim()).filter(Boolean);
  if (f.kind === "datetime") return v ? new Date(v).toISOString() : undefined;
  if (f.kind === "check") return v === "true";
  return v === "" && !f.required ? undefined : v;
}

export function ActionForm({ title, leadId, version, path, fields, extra, submitLabel, anchor }: {
  /** `anchor` overrides the default element id (action-<path>) when the path carries an id (a proposal response). */
  anchor?: string; title: string; leadId: number; version: number; path: string; fields: Field[]; extra?: Record<string, unknown>; submitLabel?: string;
}) {
  const qc = useQueryClient();
  const [vals, setVals] = useState<Record<string, string>>({});
  const [files, setFiles] = useState<Record<string, File | undefined>>({});
  const [fileErrors, setFileErrors] = useState<Record<string, string>>({});
  const m = useMutation({
    mutationFn: () => {
      if (fields.some((f) => f.kind === "file")) {
        const form = new FormData();
        form.append("version", String(version));
        for (const [k, v] of Object.entries(extra ?? {})) form.append(k, String(v));
        for (const f of fields) {
          if (f.kind === "file") { const file = files[f.name]; if (file) form.append(f.name, file); continue; }
          const c = coerce(f, vals[f.name] ?? (f.kind === "check" ? "false" : ""));
          if (c !== undefined) form.append(f.name, Array.isArray(c) ? c.join("\n") : String(c));
        }
        return leadHubApi.actionUpload(leadId, path, form);
      }
      const body: Record<string, unknown> = { version, ...extra };
      for (const f of fields) {
        const c = coerce(f, vals[f.name] ?? (f.kind === "check" ? "false" : ""));
        if (c !== undefined) body[f.name] = c;
      }
      return leadHubApi.action(leadId, path, body);
    },
    onSuccess: () => { setVals({}); setFiles({}); setFileErrors({}); void qc.invalidateQueries({ queryKey: ["leadhub"] }); void qc.invalidateQueries({ queryKey: ["sourcing"] }); },
  });
  return (
    <Stack id={anchor ?? `action-${path.replaceAll("/", "-")}`} tabIndex={-1} spacing={1} component="form" aria-label={title} onSubmit={(e) => {
      e.preventDefault();
      const errs: Record<string, string> = {};
      for (const f of fields) if (f.kind === "file") { const p = fileProblem(files[f.name], !!f.required); if (p) errs[f.name] = p; }
      setFileErrors(errs);
      if (Object.keys(errs).length === 0) m.mutate();  // a missing / invalid file never reaches the server
    }} sx={{ mt: 1 }}>
      <Typography variant="subtitle2">{title}</Typography>
      {fields.map((f) => f.kind === "file" ? (
        <Stack key={f.name} spacing={0.5}>
          <Button component="label" variant="outlined" size="small" sx={{ alignSelf: "flex-start" }}>
            {f.label}{f.required ? " *" : ""}
            <input
              hidden type="file" accept={FILE_ACCEPT} aria-label={f.label} data-testid={`file-${f.name}`}
              onChange={(e) => { const file = e.target.files?.[0]; setFiles((p) => ({ ...p, [f.name]: file })); setFileErrors((p) => ({ ...p, [f.name]: "" })); }}
            />
          </Button>
          <Typography variant="caption" color={fileErrors[f.name] ? "error" : "text.secondary"} role={fileErrors[f.name] ? "alert" : undefined}>
            {fileErrors[f.name] || files[f.name]?.name || "PDF, PNG, JPG, XLSX or EML, up to 10 MB"}
          </Typography>
        </Stack>
      ) : (
        <TextField
          key={f.name} size="small" label={f.label} required={f.required}
          select={f.kind === "select" || f.kind === "check"}
          multiline={f.kind === "lines" || f.kind === "multiline"} minRows={f.kind === "lines" ? 3 : undefined}
          type={f.kind === "number" ? "number" : f.kind === "date" ? "date" : f.kind === "datetime" ? "datetime-local" : "text"}
          slotProps={f.kind === "date" || f.kind === "datetime" ? { inputLabel: { shrink: true } } : undefined}
          helperText={f.kind === "lines" ? "One per line" : undefined}
          value={vals[f.name] ?? ""} onChange={(e) => setVals((p) => ({ ...p, [f.name]: e.target.value }))}
        >
          {f.kind === "check" ? [<MenuItem key="n" value="false">No</MenuItem>, <MenuItem key="y" value="true">Yes</MenuItem>]
            : (f.options ?? []).map((o) => <MenuItem key={o} value={o}>{o}</MenuItem>)}
        </TextField>
      ))}
      <ApiErrorAlert error={m.error} />
      <Button type="submit" variant="contained" size="small" disabled={m.isPending} sx={{ alignSelf: "flex-start" }}>{submitLabel ?? "Save"}</Button>
    </Stack>
  );
}
