import { Alert, Box, Button, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hrIapApi } from "./api";

/** Admin / Boss: the Digital Marketing coordinator who receives each pamphlet task, and the month
 * from which H05-H07 are measured from IAP events. The minimum attendees is NOT here: it is a
 * parameter of the H05 line in KRA Config. */
export function HrIapSettingsPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["hriap-settings"], queryFn: hrIapApi.settings });
  const [coordinator, setCoordinator] = useState("");
  const [from, setFrom] = useState("");
  useEffect(() => {
    if (q.data) { setCoordinator(q.data.dm_coordinator_id ? String(q.data.dm_coordinator_id) : ""); setFrom(q.data.event_based_from ?? ""); }
  }, [q.data]);
  const save = useMutation({
    mutationFn: () => hrIapApi.saveSettings({ dm_coordinator_id: coordinator ? Number(coordinator) : null, event_based_from: from || null }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["hriap-settings"] }),
  });
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">HR IAP settings</Typography>
      <ApiErrorAlert error={q.error ?? save.error} />
      {q.data && !q.data.dm_live && <Alert severity="warning">The Digital Marketing department is not live. HR cannot confirm an IAP date until it is.</Alert>}
      <Paper sx={{ p: 2 }}>
        <Stack spacing={2}>
          <TextField select size="small" label="Digital Marketing coordinator (receives the pamphlet task)" value={coordinator} onChange={(e) => setCoordinator(e.target.value)}>
            <MenuItem value="">Not set</MenuItem>
            {(q.data?.candidates ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
          </TextField>
          <TextField size="small" type="date" label="Measure H05-H07 from IAP events starting" value={from} onChange={(e) => setFrom(e.target.value)}
            slotProps={{ inputLabel: { shrink: true } }} helperText="First day of a month. Earlier months keep the manual HR submission calculation; the two are never mixed." />
          <Box><Button variant="contained" disabled={save.isPending} onClick={() => save.mutate()}>Save</Button></Box>
        </Stack>
      </Paper>
    </Stack>
  );
}
