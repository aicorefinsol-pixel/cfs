import { Alert, Box, Button, Chip, Stack, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link as RouterLink, useNavigate } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { hrPerformanceApi } from "./api";
import { averageAttendees, leadToAppointment, monthLabel, STATE_LABEL, stateColor } from "./format";
import type { HrpMonthRow } from "./types";

function currentAndPrevious(): { year: number; month: number }[] {
  const now = new Date();
  const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return [
    { year: now.getFullYear(), month: now.getMonth() + 1 },
    { year: prev.getFullYear(), month: prev.getMonth() + 1 },
  ];
}

/** HR's own monthly IAP submissions (H05-H07). HR sees only their own; Admin verifies; the Boss
 * keeps the scores. Nothing here changes a KRA score. */
export function MySubmissionsPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const months = useQuery({ queryKey: ["hrp-my-months"], queryFn: hrPerformanceApi.myMonths });
  const open = useMutation({
    mutationFn: (p: { year: number; month: number }) => hrPerformanceApi.openDraft(p.year, p.month),
    onSuccess: async (revision) => {
      await qc.invalidateQueries({ queryKey: ["hrp-my-months"] });
      navigate(`/hr-performance/revisions/${revision.id}`);
    },
  });

  const columns: Column<HrpMonthRow>[] = [
    { key: "month", header: "Month", render: (r) => monthLabel(r.year, r.month) },
    { key: "state", header: "Latest submission", render: (r) => r.latest_state
      ? <Chip size="small" color={stateColor(r.latest_state)} label={`#${r.latest_revision_no} · ${STATE_LABEL[r.latest_state]}`} /> : "—" },
    { key: "iaps", header: "Approved IAPs", render: (r) => r.baseline_totals?.iap_count ?? "—" },
    { key: "avg", header: "Avg attendees", render: (r) => r.baseline_totals ? averageAttendees(r.baseline_totals.attendees, r.baseline_totals.iap_count) : "—" },
    { key: "rate", header: "Lead to appointment", render: (r) => r.baseline_totals ? leadToAppointment(r.baseline_totals.appointments, r.baseline_totals.qualified_leads) : "—" },
    { key: "open", header: "", render: (r) => r.latest_revision_id
      ? <Button size="small" component={RouterLink} to={`/hr-performance/revisions/${r.latest_revision_id}`}>Open</Button> : null },
  ];

  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">My IAP submissions</Typography>
        <Typography color="text.secondary">
          Report the IAPs you led each month with the evidence. Admin verifies your submission; only an approved
          submission is used for your KRA. Your Boss still reviews and finalizes the scores.
        </Typography>
      </Box>
      <Stack direction="row" spacing={1} flexWrap="wrap">
        {currentAndPrevious().map((p) => (
          <Button key={`${p.year}-${p.month}`} variant="contained" disabled={open.isPending} onClick={() => open.mutate(p)}>
            Open {monthLabel(p.year, p.month)}
          </Button>
        ))}
      </Stack>
      {open.isError && <ApiErrorAlert error={open.error} />}
      {months.isError && <ApiErrorAlert error={months.error} />}
      {!months.isLoading && !months.isError && (months.data ?? []).length === 0 && (
        <Alert severity="info">No submission yet. Open a month to start one.</Alert>
      )}
      {(months.data ?? []).length > 0 && (
        <DataTable caption="My monthly IAP submissions" columns={columns} rows={months.data ?? []}
          getRowId={(r) => `${r.year}-${r.month}`} loading={months.isFetching} total={months.data?.length ?? 0}
          page={0} onPageChange={() => undefined} emptyMessage="" />
      )}
    </Stack>
  );
}
