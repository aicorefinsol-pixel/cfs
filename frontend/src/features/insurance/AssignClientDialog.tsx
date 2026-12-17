/** Insurance Manager: assign a client to an active Insurance-department employee. */
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import type { InsuranceClient } from "./clientPolicyApi";
import { isVersionConflict, serverFieldError } from "./clientPolicyLabels";
import { useAssignInsuranceClient, useReloadInsuranceClient } from "./clientPolicyQueries";
import { useResponsibleOptions } from "./queries";

export function AssignClientDialog({ client, onClose, onAssigned }: {
  client: InsuranceClient; onClose: () => void; onAssigned: (c: InsuranceClient) => void;
}) {
  const people = useResponsibleOptions();
  const assign = useAssignInsuranceClient(client.id);
  const reload = useReloadInsuranceClient(client.id);
  const [chosen, setChosen] = useState("");
  const rows = people.data ?? [];
  const conflict = isVersionConflict(assign.error);
  const fieldError = serverFieldError(assign.error, "responsible_employee");
  const gone = assign.error instanceof ApiError && assign.error.status === 404;

  return (
    <Dialog open onClose={assign.isPending ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="assign-title">
      <DialogTitle id="assign-title">Assign {client.name} to an employee</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography color="text.secondary">
            The employee becomes the client's responsible employee. Policies without a responsible employee follow the client,
            and open renewal cases nobody owned are assigned to the employee. After this the client may no longer appear in your own lists.
          </Typography>
          <TextField select size="small" label="Employee" value={chosen} onChange={(e) => setChosen(e.target.value)}
            disabled={people.isLoading} error={!!fieldError}
            helperText={fieldError ?? (!people.isLoading && rows.length === 0 ? "No active Insurance employees to choose." : undefined)}>
            {rows.map((p) => <MenuItem key={p.id} value={String(p.id)}>{p.full_name}</MenuItem>)}
          </TextField>
          {conflict ? (
            <Alert severity="warning" role="alert"
              action={<Button color="inherit" size="small" onClick={() => { reload(); onClose(); }}>Reload latest version</Button>}>
              This client was changed by someone else. Reload, then try again.
            </Alert>
          ) : gone ? (
            <Alert severity="error" role="alert">This client is no longer available to you. Go back to the Insurance clients list.</Alert>
          ) : !fieldError ? <ApiErrorAlert error={assign.error} /> : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={assign.isPending}>Cancel</Button>
        <Button variant="contained" disabled={!chosen || assign.isPending || conflict || gone}
          onClick={() => assign.mutate({ version: client.version, employee: Number(chosen) }, { onSuccess: onAssigned })}>
          Assign
        </Button>
      </DialogActions>
    </Dialog>
  );
}
