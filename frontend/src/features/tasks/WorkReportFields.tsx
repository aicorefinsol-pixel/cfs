import { Stack, TextField, Typography } from "@mui/material";

import type { TaskWorkReport } from "../../api/types";

/** D-31 (approved 18 Oct): the three required work-response fields. */
export const WORK_REPORT_FIELDS: { name: keyof WorkReport; label: string }[] = [
  { name: "work_completed", label: "Work completed" },
  { name: "outcome", label: "Outcome / result" },
  { name: "remarks", label: "Remarks / next action" },
];
export const WORK_REPORT_MAX = 2000;
export interface WorkReport { work_completed: string; outcome: string; remarks: string; }
export const EMPTY_WORK_REPORT: WorkReport = { work_completed: "", outcome: "", remarks: "" };

const length = (text: string) => Array.from(text.trim()).length; // code points, as the backend

export function workReportReady(report: WorkReport): boolean {
  return WORK_REPORT_FIELDS.every(({ name }) => length(report[name]) > 0 && length(report[name]) <= WORK_REPORT_MAX);
}

export function trimmedReport(report: WorkReport): WorkReport {
  return { work_completed: report.work_completed.trim(), outcome: report.outcome.trim(), remarks: report.remarks.trim() };
}

interface Props {
  value: WorkReport;
  onChange: (value: WorkReport) => void;
  errors?: Record<string, string[] | undefined>;
  disabled?: boolean;
  autoFocus?: boolean;
}

export function WorkReportFields({ value, onChange, errors = {}, disabled, autoFocus }: Props) {
  return (
    <Stack spacing={2}>
      {WORK_REPORT_FIELDS.map(({ name, label }, index) => {
        const count = length(value[name]);
        const fieldErrors = errors[name];
        return (
          <TextField
            key={name} label={label} value={value[name]} required multiline minRows={index === 0 ? 3 : 2}
            autoFocus={autoFocus && index === 0} disabled={disabled}
            onChange={(e) => onChange({ ...value, [name]: e.target.value })}
            error={!!fieldErrors || count > WORK_REPORT_MAX}
            helperText={fieldErrors?.join(" ") ?? `${count} / ${WORK_REPORT_MAX} characters`}
          />
        );
      })}
    </Stack>
  );
}

/** Read-only display of a submitted work report (falls back to the stored text). */
export function WorkReportView({ report, fallback }: { report?: TaskWorkReport | null; fallback?: string }) {
  if (!report) return <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", mt: 0.5 }}>{fallback}</Typography>;
  return (
    <Stack spacing={0.5} sx={{ mt: 0.5 }}>
      {WORK_REPORT_FIELDS.map(({ name, label }) => (
        <Typography key={name} variant="body2" sx={{ whiteSpace: "pre-wrap" }}><strong>{label}:</strong> {report[name]}</Typography>
      ))}
    </Stack>
  );
}
