import { Alert, Button, Paper, Stack, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hiringApi } from "./api";
import { CreateRequirementDialog } from "./CreateRequirementDialog";
import { RequirementsList } from "./RequirementsList";

/** HR: Hiring Workspace (assigned requirements). Admin: requirements management and hold approvals.
 * Boss: the same lists, read-only. Route guards only hide the screen; every call is checked on the server. */
export function HiringPage() {
  const access = useQuery({ queryKey: ["hiring-access"], queryFn: hiringApi.access });
  const [creating, setCreating] = useState(false);
  const a = access.data;
  const holds = useQuery({ queryKey: ["hiring-holds"], queryFn: hiringApi.pendingHolds, enabled: !!a?.can_read_all });
  const qc = useQueryClient();
  const decide = useMutation({
    mutationFn: (v: { id: number; decision: "APPROVE" | "REJECT" }) =>
      hiringApi.decideHold(v.id, v.decision, v.decision === "REJECT" ? "Not approved by Admin" : ""),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["hiring-holds"] }); qc.invalidateQueries({ queryKey: ["hiring-list"] }); },
  });
  const title = a?.is_hr ? "Hiring Workspace" : "Hiring requirements";
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">{title}</Typography>
      <ApiErrorAlert error={access.error} />
      {a && !a.is_hr && !a.is_admin && <Alert severity="info">Read-only view of hiring requirements, SLA status and holds.</Alert>}
      {a && (
        <Typography variant="body2" color="text.secondary">
          Each requirement has one end-to-end deadline of {a.sla_working_days} working days from the moment Admin starts it.
        </Typography>
      )}
      {a?.can_read_all && holds.data && holds.data.length > 0 && (
        <Paper sx={{ p: 2 }}>
          <Typography variant="h3" component="h2" sx={{ mb: 1 }}>SLA hold requests waiting</Typography>
          <Stack spacing={1}>
            {holds.data.map((h) => (
              <Stack key={h.id} direction="row" spacing={2} sx={{ alignItems: "center" }}>
                <RouterLink to={`/hr-hiring/requirements/${h.requirement_id}`}>{h.ref}</RouterLink>
                <Typography sx={{ flex: 1 }}>{h.title} — {h.requested_by}: {h.reason}</Typography>
                {a.is_admin && (
                  <>
                    <Button size="small" variant="contained" disabled={decide.isPending} onClick={() => decide.mutate({ id: h.id, decision: "APPROVE" })}>Approve hold</Button>
                    <Button size="small" color="error" disabled={decide.isPending} onClick={() => decide.mutate({ id: h.id, decision: "REJECT" })}>Reject</Button>
                  </>
                )}
              </Stack>
            ))}
          </Stack>
          <ApiErrorAlert error={decide.error} />
        </Paper>
      )}
      {a && <RequirementsList canCreate={a.is_admin} onCreate={() => setCreating(true)} />}
      {a?.is_admin && <CreateRequirementDialog open={creating} onClose={() => setCreating(false)} />}
    </Stack>
  );
}
