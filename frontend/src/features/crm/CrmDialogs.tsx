import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import { newRequestKey } from "../../api/requestKey";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { istToday } from "./rmDaily";

const useOptions = () => useQuery({ queryKey: ["crm-options"], queryFn: crmApi.options });
const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

/** RM logs a client activity. Meetings need mode, purpose and outcome (R11 counts only in-person
 * / video meetings, one per client per day). The server records the logging time itself.
 * R06 (item A): the activity can be linked to one of this client's open opportunities; only that
 * opportunity's "last activity" is refreshed. A client-level activity refreshes none. */
export function LogActivityDialog({ clientId, onClose }: { clientId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const options = useOptions();
  const [kind, setKind] = useState("PHONE_CALL");
  const [mode, setMode] = useState("");
  const [occurredAt, setOccurredAt] = useState("");
  const [purpose, setPurpose] = useState("");
  const [outcome, setOutcome] = useState("");
  const [notes, setNotes] = useState("");
  const [opportunity, setOpportunity] = useState("");
  const openOpps = useQuery({ queryKey: ["client-open-opportunities", clientId],
    queryFn: () => crmApi.opportunities({ client: clientId, stage: "OPEN" }) });
  const isMeeting = options.data?.activity_kinds.find((k) => k.code === kind)?.is_meeting ?? false;
  const save = useMutation({
    mutationFn: () => crmApi.logActivity({ client: clientId, kind, mode: isMeeting ? mode : "", purpose, outcome, notes,
      occurred_at: occurredAt ? new Date(occurredAt).toISOString() : null,
      opportunity: opportunity ? Number(opportunity) : null }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["client", clientId] });
      if (opportunity) await qc.invalidateQueries({ queryKey: ["client-open-opportunities", clientId] });
      onClose();
    },
  });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Log activity</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <TextField select label="Activity" value={kind} onChange={(e) => setKind(e.target.value)}>
          {(options.data?.activity_kinds ?? []).map((k) => <MenuItem key={k.code} value={k.code}>{k.name}</MenuItem>)}
        </TextField>
        {isMeeting && (
          <TextField select label="Meeting mode" required value={mode} onChange={(e) => setMode(e.target.value)} error={!!fieldErr(save.error, "mode")} helperText={fieldErr(save.error, "mode")}>
            {(options.data?.meeting_modes ?? []).map((m) => <MenuItem key={m.value} value={m.value}>{m.label}</MenuItem>)}
          </TextField>
        )}
        <TextField select label="Opportunity (optional)" value={opportunity} onChange={(e) => setOpportunity(e.target.value)}
          error={!!fieldErr(save.error, "opportunity")}
          helperText={fieldErr(save.error, "opportunity") ?? "Link this activity to an open opportunity to keep it active (R06). Leave as client-level otherwise."}>
          <MenuItem value="">Client-level (no opportunity)</MenuItem>
          {(openOpps.data?.results ?? []).map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.product_category_name}{o.potential_value ? ` · ₹${o.potential_value}` : ""} (opened {o.opened_at.slice(0, 10)})</MenuItem>)}
        </TextField>
        <TextField type="datetime-local" label="When (leave empty for now)" value={occurredAt} onChange={(e) => setOccurredAt(e.target.value)}
          slotProps={{ inputLabel: { shrink: true } }} error={!!fieldErr(save.error, "occurred_at")} helperText={fieldErr(save.error, "occurred_at") ?? "Up to 7 days back; the logging time is recorded by the server."} />
        <TextField label="Purpose" required={isMeeting} value={purpose} onChange={(e) => setPurpose(e.target.value)} error={!!fieldErr(save.error, "purpose")} helperText={fieldErr(save.error, "purpose")} />
        <TextField label="Outcome" required={isMeeting} value={outcome} onChange={(e) => setOutcome(e.target.value)} error={!!fieldErr(save.error, "outcome")} helperText={fieldErr(save.error, "outcome")} />
        <TextField label="Notes" multiline value={notes} onChange={(e) => setNotes(e.target.value)} />
        <ApiErrorAlert error={save.error} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={save.isPending || (isMeeting && (!mode || !purpose.trim() || !outcome.trim()))} onClick={() => save.mutate()}>Save</Button></DialogActions>
    </Dialog>
  );
}

/** RM submits booked business; it counts for KPIs and incentives only after MIS / Ops verify it. */
export function SubmitTransactionDialog({ clientId, onClose }: { clientId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const options = useOptions();
  // K2: the default date is today in IST (the company's calendar), not the browser's UTC date.
  const [form, setForm] = useState({ product_category: "", transaction_date: istToday(), amount: "", frequency: "ONE_TIME", external_ref: "", description: "" });
  const bucket = options.data?.product_categories.find((c) => c.code === form.product_category)?.kpi_bucket;
  // One key per opened form, reused by every retry (used only by the deferred-check intake).
  const [requestKey] = useState(newRequestKey);
  // Set when the server holds the submission for independent review instead of recording it.
  const [received, setReceived] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => crmApi.submitTransaction({ client: clientId, ...form, idempotency_key: requestKey }),
    onSuccess: async (result) => {
      if ("message" in result) {
        setReceived(result.message);
        await qc.invalidateQueries({ queryKey: ["crm-intakes-mine"] });
        return;
      }
      await qc.invalidateQueries({ queryKey: ["client", clientId] });
      onClose();
    },
    // K2: KYC changed after the page loaded (409 kyc_not_verified) - reload the client so the page
    // shows why submission is blocked; the server's message is shown here.
    onError: async (e) => { if (e instanceof ApiError && e.code === "kyc_not_verified") await qc.invalidateQueries({ queryKey: ["client", clientId] }); },
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  if (received !== null) {
    return (
      <Dialog open onClose={onClose} fullWidth maxWidth="sm">
        <DialogTitle>Submit business transaction</DialogTitle>
        <DialogContent>
          <Alert severity="info">{received}. It counts only if it is accepted. Follow it under Business transactions.</Alert>
        </DialogContent>
        <DialogActions><Button variant="contained" onClick={onClose}>Close</Button></DialogActions>
      </Dialog>
    );
  }
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Submit business transaction</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <TextField select label="Product" required value={form.product_category} onChange={set("product_category")}>
          {(options.data?.product_categories ?? []).map((c) => <MenuItem key={c.code} value={c.code}>{c.name}</MenuItem>)}
        </TextField>
        <TextField type="date" label="Transaction date" value={form.transaction_date} onChange={set("transaction_date")} slotProps={{ inputLabel: { shrink: true } }} />
        <TextField label={bucket === "SIP" ? "Monthly SIP instalment (₹)" : "Amount (₹)"} required value={form.amount} onChange={set("amount")} error={!!fieldErr(save.error, "amount")} helperText={fieldErr(save.error, "amount")} />
        <TextField select label="Frequency" value={form.frequency} onChange={set("frequency")} error={!!fieldErr(save.error, "frequency")} helperText={fieldErr(save.error, "frequency") ?? "Insurance premiums are annualised; a SIP is monthly."}>
          {["ONE_TIME", "MONTHLY", "QUARTERLY", "HALF_YEARLY", "ANNUAL"].map((f) => <MenuItem key={f} value={f}>{f.replace("_", " ").toLowerCase()}</MenuItem>)}
        </TextField>
        <TextField label="Folio / policy / loan account no." required value={form.external_ref} onChange={set("external_ref")} error={!!fieldErr(save.error, "external_ref")} helperText={fieldErr(save.error, "external_ref")} />
        <TextField label="Description" value={form.description} onChange={set("description")} />
        <ApiErrorAlert error={save.error} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={save.isPending || !form.product_category || !form.amount || !form.external_ref.trim()} onClick={() => save.mutate()}>Submit</Button></DialogActions>
    </Dialog>
  );
}
