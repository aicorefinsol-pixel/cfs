import { Alert, Chip, Stack, Typography } from "@mui/material";

import type { CompletionStatus, CompletionWarning, QuarterStatus, SnapshotInfo } from "./completionApi";
import { STATUS_COLOR, STATUS_LABEL } from "./completionApi";

export const QUARTER_STATUS_TEXT: Record<QuarterStatus, string> = {
  OFFICIAL_IN_PROGRESS: "Official · in progress (not final)",
  OFFICIAL_PENDING_FINALIZATION: "Official · closed, result not stored yet",
  OFFICIAL_FINALIZED: "Official · finalized",
  RECONSTRUCTED_INFORMATIONAL: "Reconstructed · informational",
  OFFICIAL_EVIDENCE_INCOMPLETE: "Official quarter · evidence incomplete (not final)",
  OFFICIAL_PARTIALLY_FINALIZED: "Official · partly finalized (some RM results pending)",
};

/** What the figure is. Q4 2026 is never an official KRA result, and an in-progress quarter never looks finalized. */
export function LabelBadge({ status, snapshot }: { status: QuarterStatus; snapshot?: SnapshotInfo }) {
  const color = status === "OFFICIAL_FINALIZED" ? "success" : status === "RECONSTRUCTED_INFORMATIONAL" || status === "OFFICIAL_EVIDENCE_INCOMPLETE" ? "warning" : "info";
  return (
    <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
      <Chip size="small" color={color} variant={status === "OFFICIAL_FINALIZED" ? "filled" : "outlined"} label={QUARTER_STATUS_TEXT[status]} />
      {snapshot?.assignment_data_status === "UNRESOLVED" && <Chip size="small" color="warning" label="Incomplete assignment evidence" />}
    </Stack>
  );
}

export function StatusChip({ status }: { status: CompletionStatus }) {
  return <Chip size="small" color={STATUS_COLOR[status]} variant={status === "NOT_STARTED" ? "outlined" : "filled"} label={STATUS_LABEL[status]} />;
}

export function Warnings({ warnings }: { warnings: CompletionWarning[] }) {
  return (
    <>
      {warnings.map((w) => (
        <Alert key={w.code} severity={w.code === "ASSIGNMENT_EVIDENCE_INCOMPLETE" ? "warning" : "info"}>
          <Stack spacing={0.5}>
            <Typography variant="body2">{w.message}</Typography>
            {w.unresolved_count !== undefined && w.unresolved_count > 0 && (
              <Typography variant="caption">
                Clients without proven history: {w.unresolved_count} (they are not in any denominator).
                {w.reasons && ` Reasons: ${Object.entries(w.reasons).map(([r, n]) => `${r.replace(/_/g, " ").toLowerCase()} (${n})`).join(", ")}.`}
              </Typography>
            )}
            {w.clients && w.clients.length > 0 && (
              <Typography variant="caption" aria-label="Unresolved clients (Admin only)">
                Admin only, client ids: {w.clients.map((c) => `${c.client_id} (${c.reason.replace(/_/g, " ").toLowerCase()})`).join(", ")}
              </Typography>
            )}
          </Stack>
        </Alert>
      ))}
    </>
  );
}
