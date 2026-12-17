/** Portfolio Package 3: pieces shared by the Operations, independent-review and escalation pages. */
import { Alert, Chip, Stack, Typography } from "@mui/material";
import type { ReactNode } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import type { PortfolioAccess, TaskReview, TaskStatus } from "./changesApi";
import { usePortfolioAccess } from "./changesQueries";

/** Renders `children` only when the feature is on and the person holds `flag`; otherwise a plain message.
 * The server decides every action regardless. */
export function AccessGate({ flag, children }: { flag: (a: PortfolioAccess) => boolean; children: (a: PortfolioAccess) => ReactNode }) {
  const access = usePortfolioAccess();
  if (access.isPending) return <Typography>Loading…</Typography>;
  if (access.isError && (access.error as { status?: number }).status !== 404) return <ApiErrorAlert error={access.error} />;
  if (!access.data || !flag(access.data)) return <Alert severity="info">This page is not available to you.</Alert>;
  return <>{children(access.data)}</>;
}

/** "Executed", "Review pending" and "Escalation open" are three separate facts, shown as three separate badges.
 * There is no deadline and no overdue indicator. */
export function TaskBadges({ status, reviewStatus, escalationOpen }: {
  status: TaskStatus; reviewStatus: TaskReview["status"] | null; escalationOpen: boolean;
}) {
  return (
    <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", gap: 0.5 }}>
      <Chip size="small" color={status === "EXECUTED" ? "success" : status === "CANCELLED" ? "error" : "default"} variant={status === "CANCELLED" ? "outlined" : "filled"}
        label={status === "EXECUTED" ? "Executed" : status === "CANCELLED" ? "Cancelled" : "Pending"} />
      {reviewStatus === "PENDING" && <Chip size="small" color="info" label="Review pending" />}
      {reviewStatus === "SATISFACTORY" && <Chip size="small" color="success" variant="outlined" label="Review satisfactory" />}
      {reviewStatus === "EXCEPTION_RAISED" && <Chip size="small" color="warning" variant="outlined" label="Review exception raised" />}
      {escalationOpen && <Chip size="small" color="error" label="Escalation open" />}
    </Stack>
  );
}
