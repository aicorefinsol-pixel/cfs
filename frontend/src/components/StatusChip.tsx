/** P7 (27 Oct 2026, design review): status shown as a small coloured pill, as in the design's
 * tables. The text is always the label, so colour never carries the meaning alone. */
import { Chip } from "@mui/material";

export type StatusTone = "neutral" | "info" | "success" | "warning" | "error";
const COLOR = { neutral: "default", info: "info", success: "success", warning: "warning", error: "error" } as const;

export function StatusChip({ label, tone = "neutral" }: { label: string; tone?: StatusTone }) {
  return <Chip size="small" variant="outlined" color={COLOR[tone]} label={label} />;
}
