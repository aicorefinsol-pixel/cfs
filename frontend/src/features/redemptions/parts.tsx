import { Alert, Box, Paper, Stack, Typography } from "@mui/material";

import { StatusChip } from "../../components/StatusChip";
import { DateTimeText, formatBusinessDate } from "../../components/DateTimeText";
import type { ExecutionStatus, RedemptionAmounts, RedemptionEvent, RequestStatus } from "./api";
import { EXCEPTION_LABEL, EXECUTION_STATUS_LABEL, EXECUTION_STATUS_TONE, eventLabel, inr, REQUEST_STATUS_LABEL, REQUEST_STATUS_TONE } from "./labels";

export const RequestStatusChip = ({ status }: { status: RequestStatus }) =>
  <StatusChip label={REQUEST_STATUS_LABEL[status]} tone={REQUEST_STATUS_TONE[status]} />;
export const ExecutionStatusChip = ({ status }: { status: ExecutionStatus }) =>
  <StatusChip label={EXECUTION_STATUS_LABEL[status]} tone={EXECUTION_STATUS_TONE[status]} />;

export const Facts = ({ rows, label }: { rows: [string, React.ReactNode][]; label: string }) => (
  <Paper component="section" aria-label={label} sx={{ p: 2 }}>
    <Typography variant="h3" component="h2" sx={{ mb: 1 }}>{label}</Typography>
    <Box component="dl" sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", sm: "220px 1fr" }, rowGap: 0.75, m: 0 }}>
      {rows.map(([k, v]) => (<Box key={k} sx={{ display: "contents" }}><Typography component="dt" color="text.secondary">{k}</Typography><Typography component="dd" sx={{ m: 0 }}>{v}</Typography></Box>))}
    </Box>
  </Paper>
);

export function AmountsPanel({ amounts }: { amounts: RedemptionAmounts }) {
  return <Facts label="Amounts" rows={[
    ["Requested", inr(amounts.requested)], ["Approved", inr(amounts.approved)],
    ["Recorded or verified (reserved)", inr(amounts.reserved)], ["Verified (actual outflow)", inr(amounts.verified)],
    ["Waiting for verification", inr(amounts.pending)], ["Remaining to execute", inr(amounts.remaining)],
  ]} />;
}

/** The append-only history: who did what, when, with the reason and any two-role exception. */
export function HistoryPanel({ events }: { events: RedemptionEvent[] }) {
  return (
    <Paper component="section" aria-label="History" sx={{ p: 2 }}>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>History</Typography>
      <Stack spacing={1} component="ol" sx={{ listStyle: "none", p: 0, m: 0 }}>
        {events.map((e) => (
          <li key={e.id}>
            <Typography><strong>{eventLabel(e.action)}</strong> · {e.actor.name} · <DateTimeText value={e.created_at} /></Typography>
            {e.reason && <Typography color="text.secondary">Reason: {e.reason}</Typography>}
            {e.reference && <Typography color="text.secondary">Reference: {e.reference}</Typography>}
            {e.exception_kind && <Alert severity="warning" sx={{ mt: 0.5 }}>{EXCEPTION_LABEL[e.exception_kind] ?? e.exception_kind}: {e.exception_reason} ({e.exception_reference})</Alert>}
          </li>
        ))}
      </Stack>
    </Paper>
  );
}

export const day = (v: string | null) => (v ? formatBusinessDate(v) : "—");
