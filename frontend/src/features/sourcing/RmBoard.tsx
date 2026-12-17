/** SIP / Lumpsum: choose the Relationship Manager who will own the client.
 * The Operations employee drags the prospect card onto an RM card. The same action is available
 * without a mouse: every RM card is a button (Enter / Space / tap selects it) and there is a
 * plain "Select RM" dropdown. A success message names the RM; reassignment keeps the history. */
import { Alert, Box, Button, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { sourcingApi, type RmRef, type Workspace } from "./sourcingApi";

export function RmBoard({ ws }: { ws: Workspace }) {
  const qc = useQueryClient();
  const [dragging, setDragging] = useState(false);
  const [over, setOver] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const [pick, setPick] = useState("");
  const owner = ws.info.client_owner;
  const editable = ws.abilities.can_select_rm;
  const m = useMutation({
    mutationFn: (rm: RmRef) => sourcingApi.selectClientOwner(ws.id, ws.version, rm.id).then(() => rm),
    onSuccess: (rm) => {
      setMessage(`${rm.full_name} is now the client owner for ${ws.info.name}.`);
      qc.invalidateQueries({ queryKey: ["sourcing"] });
    },
    onSettled: () => { setOver(null); setDragging(false); },
  });
  const choose = (rm: RmRef) => { setMessage(""); m.mutate(rm); };

  return (
    <Paper sx={{ p: 2 }} aria-labelledby="rm-board-title">
      <Typography id="rm-board-title" variant="h3" component="h2">Relationship Manager (client owner)</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        The selected RM owns the client after completion and appears with the client in that RM&apos;s client list.
        The RM receives no sourcing credit. Completion is blocked until an RM is selected.
      </Typography>
      <Alert severity={owner ? "success" : "warning"} role="status" sx={{ mb: 1 }}>
        {owner ? `Selected RM: ${owner.full_name}` : "No RM selected yet."}
      </Alert>
      {message && <Alert severity="success" role="status" sx={{ mb: 1 }}>{message}</Alert>}
      {editable ? (
        <Stack spacing={2}>
          <Box
            draggable
            role="group"
            aria-label={`Prospect card: ${ws.info.name}. Drag it onto a Relationship Manager, or use the buttons below.`}
            data-testid="prospect-card"
            onDragStart={(e) => { e.dataTransfer.setData("text/plain", String(ws.id)); e.dataTransfer.effectAllowed = "move"; setDragging(true); }}
            onDragEnd={() => setDragging(false)}
            sx={{ p: 1.5, border: 2, borderColor: "primary.main", borderRadius: 1, cursor: "grab", maxWidth: 320, bgcolor: "background.paper" }}
          >
            <Typography variant="subtitle2" component="span" sx={{ display: "block" }}>{ws.info.name}</Typography>
            <Typography variant="caption">{ws.info.product_label} · {ws.info.mobile}</Typography>
          </Box>
          <Stack direction="row" spacing={1.5} sx={{ flexWrap: "wrap" }}>
            {ws.relationship_managers.map((rm) => {
              const selected = owner?.id === rm.id;
              return (
                <Box
                  key={rm.id}
                  component="button"
                  type="button"
                  data-testid={`rm-card-${rm.id}`}
                  aria-pressed={selected}
                  aria-label={`Select ${rm.full_name} as Relationship Manager`}
                  disabled={m.isPending}
                  onClick={() => !selected && choose(rm)}
                  onDragOver={(e) => { if (dragging) { e.preventDefault(); setOver(rm.id); } }}
                  onDragLeave={() => setOver(null)}
                  onDrop={(e) => { e.preventDefault(); if (!selected) choose(rm); else setOver(null); }}
                  sx={{
                    p: 1.5, minWidth: 180, textAlign: "left", cursor: "pointer", font: "inherit", borderRadius: 1,
                    border: 2, borderStyle: over === rm.id ? "dashed" : "solid",
                    borderColor: selected ? "success.main" : over === rm.id ? "primary.main" : "divider",
                    bgcolor: selected ? "success.light" : "background.paper", color: "text.primary",
                  }}
                >
                  <Typography variant="subtitle2" component="span" sx={{ display: "block" }}>{rm.full_name}</Typography>
                  <Typography variant="caption">{selected ? "Selected" : "Drop here or press Enter"}</Typography>
                </Box>
              );
            })}
            {ws.relationship_managers.length === 0 && <Typography variant="body2">No active Relationship Managers found.</Typography>}
          </Stack>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
            <TextField select size="small" label="Select RM" value={pick} sx={{ minWidth: 240 }} onChange={(e) => setPick(e.target.value)}>
              {ws.relationship_managers.filter((r) => r.id !== owner?.id).map((r) => <MenuItem key={r.id} value={String(r.id)}>{r.full_name}</MenuItem>)}
            </TextField>
            <Button variant="outlined" disabled={!pick || m.isPending}
              onClick={() => { const rm = ws.relationship_managers.find((r) => String(r.id) === pick); if (rm) { choose(rm); setPick(""); } }}>
              Assign RM
            </Button>
          </Stack>
        </Stack>
      ) : (
        <Typography variant="body2">Only the processing employee, the Operations manager or Admin can change the RM.</Typography>
      )}
      <ApiErrorAlert error={m.error} />
    </Paper>
  );
}
