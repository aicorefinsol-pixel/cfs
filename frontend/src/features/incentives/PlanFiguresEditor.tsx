/** I-05 (round 2): an Admin edits the figures of a DRAFT incentive plan - slabs and eligibility
 * minimums - or starts a new DRAFT version of an active / retired plan. The server only allows
 * changes while the plan is DRAFT (also enforced in the database), audits every change and, when
 * an Admin had already confirmed the figures, re-opens the confirmation. No figure is suggested here. */
import {
  Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableHead, TableRow,
  TextField, Typography,
} from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { incentivesApi } from "../../api/endpoints";
import type { IncentivePlan } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";

type Slab = IncentivePlan["slabs"][number];
type Minimum = IncentivePlan["minimums"][number];
type Edit =
  | { kind: "slab"; row: Slab } | { kind: "minimum"; row: Minimum }
  | { kind: "remove-slab"; row: Slab } | { kind: "remove-minimum"; row: Minimum }
  | { kind: "version" };

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

export function PlanFiguresEditor({ plan }: { plan: IncentivePlan }) {
  const qc = useQueryClient();
  const draft = plan.status === "DRAFT";
  const [edit, setEdit] = useState<Edit | null>(null);
  const [values, setValues] = useState({ min_amount: "", max_amount: "", rate_pct: "", threshold: "", reason: "", effective_from: "" });
  const start = (next: Edit) => {
    run.reset();
    setValues({
      min_amount: next.kind === "slab" ? next.row.min_amount : "", max_amount: next.kind === "slab" ? next.row.max_amount ?? "" : "",
      rate_pct: next.kind === "slab" ? next.row.rate_pct : "", threshold: next.kind === "minimum" ? next.row.threshold : "",
      reason: "", effective_from: "",
    });
    setEdit(next);
  };
  const run = useMutation({
    mutationFn: async () => {
      const e = edit!;
      if (e.kind === "slab") {
        return incentivesApi.editSlab(e.row.id, { min_amount: values.min_amount, max_amount: values.max_amount.trim() ? values.max_amount : null, rate_pct: values.rate_pct });
      }
      if (e.kind === "minimum") return incentivesApi.editMinimum(e.row.id, { threshold: values.threshold });
      if (e.kind === "remove-slab") return incentivesApi.removeSlab(e.row.id, values.reason);
      if (e.kind === "remove-minimum") return incentivesApi.removeMinimum(e.row.id, values.reason);
      return incentivesApi.newVersion(plan.id, values.effective_from);
    },
    onSuccess: async () => { setEdit(null); await qc.invalidateQueries({ queryKey: ["incentive-plans"] }); },
  });
  const set = (k: keyof typeof values) => (e: { target: { value: string } }) => setValues({ ...values, [k]: e.target.value });
  const ready = edit?.kind === "slab" ? values.min_amount.trim() && values.rate_pct.trim()
    : edit?.kind === "minimum" ? values.threshold.trim()
      : edit?.kind === "version" ? !!values.effective_from : values.reason.trim();
  const titles: Record<Edit["kind"], string> = {
    slab: "Edit slab", minimum: "Edit minimum", "remove-slab": "Remove slab", "remove-minimum": "Remove minimum", version: `New DRAFT version of ${plan.code}`,
  };
  return (
    <Box sx={{ mt: 1 }} aria-label={`Figures of ${plan.code} v${plan.version}`} component="section">
      <Table size="small" aria-label={`Slabs of ${plan.code} v${plan.version}`}>
        <TableHead><TableRow><TableCell>Slab</TableCell><TableCell>From ₹</TableCell><TableCell>Below ₹</TableCell><TableCell>Rate %</TableCell><TableCell /></TableRow></TableHead>
        <TableBody>
          {plan.slabs.map((s) => (
            <TableRow key={s.id}>
              <TableCell>{s.kpi_bucket} · {s.basis.toLowerCase()}</TableCell><TableCell>{s.min_amount}</TableCell>
              <TableCell>{s.max_amount ?? "—"}</TableCell><TableCell>{s.rate_pct}</TableCell>
              <TableCell>{draft && (
                <Stack direction="row" spacing={0.5}>
                  <Button size="small" aria-label={`Edit slab from ${s.min_amount}`} onClick={() => start({ kind: "slab", row: s })}>Edit</Button>
                  <Button size="small" color="warning" aria-label={`Remove slab from ${s.min_amount}`} onClick={() => start({ kind: "remove-slab", row: s })}>Remove</Button>
                </Stack>)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Table size="small" aria-label={`Minimums of ${plan.code} v${plan.version}`}>
        <TableHead><TableRow><TableCell>Minimum</TableCell><TableCell>Threshold</TableCell><TableCell /></TableRow></TableHead>
        <TableBody>
          {plan.minimums.map((m) => (
            <TableRow key={m.id}>
              <TableCell>{m.kpi_bucket} · {m.measure === "COUNT" ? "cases" : "amount"}</TableCell><TableCell>{m.threshold}</TableCell>
              <TableCell>{draft && (
                <Stack direction="row" spacing={0.5}>
                  <Button size="small" aria-label={`Edit ${m.kpi_bucket} minimum`} onClick={() => start({ kind: "minimum", row: m })}>Edit</Button>
                  <Button size="small" color="warning" aria-label={`Remove ${m.kpi_bucket} minimum`} onClick={() => start({ kind: "remove-minimum", row: m })}>Remove</Button>
                </Stack>)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {!draft && <Button size="small" sx={{ mt: 1 }} onClick={() => start({ kind: "version" })}>New version (to change figures)</Button>}
      {draft && <Typography variant="caption" color="text.secondary">Changing a figure that was already confirmed requires confirming the figures again before activation.</Typography>}
      <Dialog open={!!edit} onClose={() => setEdit(null)} fullWidth maxWidth="xs" aria-labelledby="figure-title">
        <DialogTitle id="figure-title">{edit ? titles[edit.kind] : ""}</DialogTitle>
        <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
          {edit?.kind === "slab" && (<>
            <TextField label="From (₹)" value={values.min_amount} onChange={set("min_amount")} error={!!fieldErr(run.error, "min_amount")} helperText={fieldErr(run.error, "min_amount")} />
            <TextField label="Below (₹, empty = no upper limit)" value={values.max_amount} onChange={set("max_amount")} error={!!fieldErr(run.error, "max_amount")} helperText={fieldErr(run.error, "max_amount")} />
            <TextField label="Rate (%)" value={values.rate_pct} onChange={set("rate_pct")} error={!!fieldErr(run.error, "rate_pct")} helperText={fieldErr(run.error, "rate_pct")} />
          </>)}
          {edit?.kind === "minimum" && (
            <TextField label="Threshold" value={values.threshold} onChange={set("threshold")} error={!!fieldErr(run.error, "threshold")} helperText={fieldErr(run.error, "threshold")} />
          )}
          {(edit?.kind === "remove-slab" || edit?.kind === "remove-minimum") && (
            <TextField label="Reason (required)" value={values.reason} onChange={set("reason")} error={!!fieldErr(run.error, "reason")} helperText={fieldErr(run.error, "reason")} />
          )}
          {edit?.kind === "version" && (
            <TextField type="date" label="Effective from" value={values.effective_from} onChange={set("effective_from")} slotProps={{ inputLabel: { shrink: true } }}
              helperText="The new version starts as a DRAFT with these figures; they need confirming before activation." />
          )}
          <ApiErrorAlert error={run.error} />
        </Stack></DialogContent>
        <DialogActions><Button onClick={() => setEdit(null)}>Cancel</Button>
          <Button variant="contained" disabled={!ready || run.isPending} onClick={() => run.mutate()}>Save</Button></DialogActions>
      </Dialog>
    </Box>
  );
}
