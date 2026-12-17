import { Alert, Box, Button, Chip, Stack, Tab, Tabs, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { hrPerformanceApi } from "./api";
import { averageAttendees, leadToAppointment, monthLabel, STATE_LABEL, stateColor } from "./format";
import type { HrpQueueRow } from "./types";

/** Admin verifies HR's monthly IAP submissions; the Boss can read the same list (read-only). */
export function HrSubmissionQueuePage() {
  const [state, setState] = useState<"pending" | "decided">("pending");
  const list = useQuery({ queryKey: ["hrp-queue", state], queryFn: () => hrPerformanceApi.queue(state) });
  const columns: Column<HrpQueueRow>[] = [
    { key: "who", header: "HR employee", render: (r) => r.employee_name },
    { key: "month", header: "Month", render: (r) => monthLabel(r.year, r.month) },
    { key: "rev", header: "Submission", render: (r) => (
      <Stack direction="row" spacing={1} alignItems="center">
        <Chip size="small" color={stateColor(r.state)} label={`#${r.revision_no} · ${STATE_LABEL[r.state]}`} />
        {r.is_correction && <Chip size="small" variant="outlined" label="Correction" />}
      </Stack>) },
    { key: "iaps", header: "IAPs", render: (r) => r.totals.iap_count },
    { key: "avg", header: "Avg attendees", render: (r) => averageAttendees(r.totals.attendees, r.totals.iap_count) },
    { key: "rate", header: "Lead to appointment", render: (r) => leadToAppointment(r.totals.appointments, r.totals.qualified_leads) },
    { key: "at", header: "Submitted", render: (r) => <DateTimeText value={r.submitted_at} /> },
    { key: "open", header: "", render: (r) => <Button size="small" component={RouterLink} to={`/hr-performance/revisions/${r.id}`}>Review</Button> },
  ];
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">HR IAP submissions</Typography>
        <Typography color="text.secondary">
          Check the figures against the evidence. Approve, or reject with a reason. You cannot edit a submitted figure.
        </Typography>
      </Box>
      <Tabs value={state} onChange={(_e, v) => setState(v)} aria-label="HR submission state">
        <Tab value="pending" label="To verify" />
        <Tab value="decided" label="Decided" />
      </Tabs>
      {list.isError && <ApiErrorAlert error={list.error} />}
      {!list.isLoading && !list.isError && (list.data ?? []).length === 0 && (
        <Alert severity="info">{state === "pending" ? "No submission is waiting for verification." : "No decisions yet."}</Alert>
      )}
      {(list.data ?? []).length > 0 && (
        <DataTable caption="HR IAP submissions" columns={columns} rows={list.data ?? []} getRowId={(r) => r.id}
          loading={list.isFetching} total={list.data?.length ?? 0} page={0} onPageChange={() => undefined} emptyMessage="" />
      )}
    </Stack>
  );
}
