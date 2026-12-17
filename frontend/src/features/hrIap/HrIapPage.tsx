import { Alert, Stack, Tab, Tabs, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { hrIapApi } from "./api";
import { EventsTable } from "./EventsTable";
import { PreIapTab } from "./PreIapTab";
import { RecorderTab } from "./RecorderTab";

/** HR-only IAP Management workspace: exactly two tabs. Admin and Boss get a read-only event list.
 * HR events are never mixed with the RM IAP screens (/crm/iaps). */
export function HrIapPage() {
  const access = useQuery({ queryKey: ["hriap-access"], queryFn: hrIapApi.access });
  const [tab, setTab] = useState(0);
  if (access.data && !access.data.is_hr) {
    return (
      <Stack spacing={2}>
        <Typography variant="h2" component="h1">HR IAP events</Typography>
        <Alert severity="info">Read-only view of HR-led IAP events, applied minimums and evidence status.</Alert>
        <EventsTable readOnly />
      </Stack>
    );
  }
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">IAP Management</Typography>
      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="IAP Management">
        <Tab label="Pre-IAP Leads" id="hriap-tab-0" aria-controls="hriap-panel-0" />
        <Tab label="IAP Recorder" id="hriap-tab-1" aria-controls="hriap-panel-1" />
      </Tabs>
      <div role="tabpanel" id={`hriap-panel-${tab}`} aria-labelledby={`hriap-tab-${tab}`}>
        {tab === 0 ? <PreIapTab onOpenRecorder={() => setTab(1)} /> : <RecorderTab />}
      </div>
    </Stack>
  );
}
