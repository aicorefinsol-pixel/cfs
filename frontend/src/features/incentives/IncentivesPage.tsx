import { Alert, Box, Button, Card, CardContent, Chip, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { incentivesApi } from "../../api/endpoints";
import { PERM } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { istToday } from "../crm/rmDaily";
import { PlanFiguresEditor } from "./PlanFiguresEditor";

/** Statements (own for an RM; all for Boss / Admin). Calculate -> approve (never your own) -> one
 * payment record. A plan stays inactive until an Admin activates it. */
export function IncentivesPage() {
  const qc = useQueryClient();
  const { hasPerm } = useAuth();
  const approver = hasPerm(PERM.approveIncentive);
  const statements = useQuery({ queryKey: ["incentive-statements"], queryFn: () => incentivesApi.statements({}) });
  const plans = useQuery({ queryKey: ["incentive-plans"], queryFn: incentivesApi.plans, enabled: hasPerm(PERM.viewIncentives) || hasPerm(PERM.configureIncentives) });
  const [calc, setCalc] = useState({ employee: "", month: "" });
  const [payRef, setPayRef] = useState<Record<number, string>>({});
  const [confirmNote, setConfirmNote] = useState<Record<number, string>>({});
  const [holdReason, setHoldReason] = useState<Record<number, string>>({});
  const refresh = () => qc.invalidateQueries({ queryKey: ["incentive-statements"] });
  const calculate = useMutation({
    mutationFn: () => incentivesApi.calculate(Number(calc.employee), Number(calc.month.slice(0, 4)), Number(calc.month.slice(5, 7))),
    onSuccess: refresh,
  });
  const approve = useMutation({ mutationFn: (s: { id: number; version: number }) => incentivesApi.approve(s.id, s.version), onSuccess: refresh });
  const pay = useMutation({ mutationFn: (s: { id: number; version: number }) => incentivesApi.pay(s.id, s.version, istToday(), payRef[s.id] ?? "") /* N1: IST date, not UTC */, onSuccess: refresh });
  const confirmValues = useMutation({ mutationFn: (id: number) => incentivesApi.confirmPlanValues(id, confirmNote[id] ?? ""), onSuccess: () => qc.invalidateQueries({ queryKey: ["incentive-plans"] }) });
  const hold = useMutation({ mutationFn: (a: { id: number; version: number; release: boolean }) => incentivesApi.hold(a.id, a.version, holdReason[a.id] ?? "", a.release), onSuccess: refresh });
  const activate = useMutation({ mutationFn: (id: number) => incentivesApi.activatePlan(id), onSuccess: () => qc.invalidateQueries({ queryKey: ["incentive-plans"] }) });
  return (
    <Stack spacing={2}>
      <Box><Typography variant="h2" component="h1">Incentives</Typography>
        <Typography color="text.secondary">Only verified business counts. Values marked as placeholders in the policy keep a plan inactive until an Admin activates it.</Typography></Box>
      {(plans.data ?? []).map((p) => (
        <Card key={p.id} variant="outlined" component="section" aria-label={`Plan ${p.code}`}><CardContent>
          <Typography variant="subtitle1">{p.name} <Chip size="small" label={p.status} /> {p.has_placeholder_values && <Chip size="small" color="warning" label="placeholder values" />}</Typography>
          <Typography variant="body2">Minimums: {p.minimums.map((m) => `${m.kpi_bucket} ${m.measure === "COUNT" ? `${m.threshold} cases` : `₹${m.threshold}`}`).join(" · ")}</Typography>
          <Typography variant="body2">Activation bonus ₹{p.activation_bonus}; slabs: {p.slabs.map((s) => `₹${s.min_amount}${s.max_amount ? `–${s.max_amount}` : "+"}: ${s.rate_pct}%`).join(" · ")}</Typography>
          {hasPerm(PERM.configureIncentives) && <PlanFiguresEditor plan={p} />}
          {p.activation_problems.length > 0 && <Alert severity="info">{p.activation_problems.join(" ")}</Alert>}
          {p.status === "DRAFT" && p.has_placeholder_values && hasPerm(PERM.configureIncentives) && (
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              <TextField size="small" label="Approved by / policy reference" value={confirmNote[p.id] ?? ""} onChange={(e) => setConfirmNote({ ...confirmNote, [p.id]: e.target.value })} />
              <Button size="small" variant="outlined" disabled={!(confirmNote[p.id] ?? "").trim() || confirmValues.isPending} onClick={() => confirmValues.mutate(p.id)}>Confirm values</Button>
            </Stack>
          )}
          {p.status === "DRAFT" && hasPerm(PERM.configureIncentives) && <Button size="small" onClick={() => activate.mutate(p.id)}>Activate</Button>}
        </CardContent></Card>
      ))}
      <ApiErrorAlert error={activate.error ?? confirmValues.error ?? calculate.error ?? approve.error ?? pay.error ?? hold.error} />
      {approver && (
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <TextField size="small" label="Employee ID" value={calc.employee} onChange={(e) => setCalc({ ...calc, employee: e.target.value })} />
          <TextField size="small" type="month" label="Month" value={calc.month} onChange={(e) => setCalc({ ...calc, month: e.target.value })} slotProps={{ inputLabel: { shrink: true } }} />
          <Button variant="outlined" disabled={!calc.employee || !calc.month || calculate.isPending} onClick={() => calculate.mutate()}>Calculate</Button>
        </Stack>
      )}
      {statements.isError && <ApiErrorAlert error={statements.error} />}
      {(statements.data?.results ?? []).map((s) => (
        <Card key={s.id} variant="outlined" component="section" aria-label={`Statement ${s.id}`}><CardContent>
          <Typography variant="subtitle1">{s.employee_name} · {s.year}-{String(s.month).padStart(2, "0")} · <Chip size="small" label={s.status} /></Typography>
          <Typography variant="body2">{s.eligible ? `Total ₹${s.total_amount}` : `Not eligible: ${s.ineligible_reason}`}</Typography>
          {s.payment && <Typography variant="body2">Paid ₹{s.payment.amount} on {s.payment.paid_on} ({s.payment.payment_ref})</Typography>}
          {s.hold_reason && <Typography variant="body2">On hold: {s.hold_reason}</Typography>}
          {approver && s.status === "CALCULATED" && s.eligible && <Button size="small" onClick={() => approve.mutate(s)}>Approve</Button>}
          {hasPerm(PERM.holdIncentive) && (s.status === "CALCULATED" || s.status === "APPROVED") && (
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              <TextField size="small" label="Hold reason" value={holdReason[s.id] ?? ""} onChange={(e) => setHoldReason({ ...holdReason, [s.id]: e.target.value })} />
              <Button size="small" color="warning" disabled={!(holdReason[s.id] ?? "").trim() || hold.isPending} onClick={() => hold.mutate({ id: s.id, version: s.version, release: false })}>Hold</Button>
            </Stack>
          )}
          {hasPerm(PERM.holdIncentive) && s.status === "ON_HOLD" && <Button size="small" onClick={() => hold.mutate({ id: s.id, version: s.version, release: true })}>Release hold</Button>}
          {hasPerm(PERM.markIncentivePaid) && s.status === "APPROVED" && (
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              <TextField size="small" label="Payment reference" value={payRef[s.id] ?? ""} onChange={(e) => setPayRef({ ...payRef, [s.id]: e.target.value })} />
              <Button size="small" variant="contained" disabled={!(payRef[s.id] ?? "").trim()} onClick={() => pay.mutate(s)}>Record payment</Button>
            </Stack>
          )}
        </CardContent></Card>
      ))}
      {!statements.isLoading && !statements.isError && (statements.data?.results ?? []).length === 0 && <Alert severity="info">No incentive statements.</Alert>}
    </Stack>
  );
}
