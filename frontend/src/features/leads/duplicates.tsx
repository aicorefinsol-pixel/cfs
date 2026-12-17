import { Alert, Box } from "@mui/material";

import { ApiError } from "../../api/apiClient";
import type { LeadDuplicate } from "../../api/types";
import { LEAD_STAGE_LABEL } from "./labels";

/** The server's duplicate warning (409 duplicate_phone_found) carries the matching leads. */
export function duplicatesFrom(error: unknown): LeadDuplicate[] | null {
  if (!(error instanceof ApiError) || error.code !== "duplicate_phone_found") return null;
  const d = (error.fields as unknown as Record<string, unknown>)?.duplicates;
  return Array.isArray(d) ? (d as LeadDuplicate[]) : [];
}

export function DuplicateWarning({ duplicates }: { duplicates: LeadDuplicate[] }) {
  return (
    <Alert severity="warning" role="alert">
      A lead with this phone number already exists. Check before creating another.
      <Box component="ul" sx={{ m: 0, pl: 3 }}>
        {duplicates.map((d) => (
          <li key={d.id}>{d.ref}, {d.name} ({LEAD_STAGE_LABEL[d.stage]}{d.assigned_rm ? `, with ${d.assigned_rm}` : ""})</li>
        ))}
      </Box>
    </Alert>
  );
}
