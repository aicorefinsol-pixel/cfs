import { Alert, Stack, Typography } from "@mui/material";

import { EventsTable } from "./EventsTable";

/** IAP Recorder: every Interested prospect has exactly one event here. Open one to confirm the date,
 * record the session, file the evidence and submit to Digital Marketing. */
export function RecorderTab() {
  return (
    <Stack spacing={2}>
      <Typography color="text.secondary">
        Events appear here when a Pre-IAP prospect is marked Interested. The minimum attendees shown on each event is the
        value applied when its date was confirmed.
      </Typography>
      <Alert severity="info">A confirmed date creates the Digital Marketing schedule entry and the pamphlet task immediately.</Alert>
      <EventsTable />
    </Stack>
  );
}
