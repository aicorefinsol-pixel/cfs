import { Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hiringApi } from "./api";

/** Admin only. The initiation time is set by the server; nothing here sends one. */
export function CreateRequirementDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const options = useQuery({ queryKey: ["hiring-options"], queryFn: hiringApi.options, enabled: open });
  const [f, setF] = useState({ title: "", department: "", vacancies: "1", jd_details: "", hr_owner: "" });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  const create = useMutation({
    mutationFn: () => hiringApi.create({ title: f.title, department: Number(f.department), vacancies: Number(f.vacancies), jd_details: f.jd_details, hr_owner: Number(f.hr_owner) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["hiring-list"] }); setF({ title: "", department: "", vacancies: "1", jd_details: "", hr_owner: "" }); onClose(); },
  });
  const ready = f.title.trim().length >= 3 && f.department && Number(f.vacancies) >= 1 && f.hr_owner;
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>New hiring requirement</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <ApiErrorAlert error={create.error ?? options.error} />
          <TextField label="Job title / designation" value={f.title} onChange={set("title")} required />
          <TextField select label="Department" value={f.department} onChange={set("department")} required>
            {(options.data?.departments ?? []).map((d) => <MenuItem key={d.id} value={String(d.id)}>{d.name}</MenuItem>)}
          </TextField>
          <TextField label="Number of vacancies" type="number" value={f.vacancies} onChange={set("vacancies")} slotProps={{ htmlInput: { min: 1 } }} required />
          <TextField label="JD details" value={f.jd_details} onChange={set("jd_details")} multiline minRows={3} />
          <TextField select label="Responsible HR" value={f.hr_owner} onChange={set("hr_owner")} required>
            {(options.data?.hr_employees ?? []).map((e) => <MenuItem key={e.id} value={String(e.id)}>{e.name}</MenuItem>)}
          </TextField>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!ready || create.isPending} onClick={() => create.mutate()}>Create and start SLA</Button>
      </DialogActions>
    </Dialog>
  );
}
