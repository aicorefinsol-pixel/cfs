/** Portfolio Package 3: the RM's editable proposal. "Add Another Product" opens the five areas; the area the
 * RM picks becomes the section heading (sections are never numbered). Every section carries the same six
 * fields. "Nothing Changes" needs a reason and cannot be combined with sections. Amounts are optional:
 * blank is sent as null (unavailable), never as zero. A manually typed product never creates a Product
 * Master record. The server re-checks everything. */
import {
  Alert, Autocomplete, Box, Button, Checkbox, Chip, FormControlLabel, Menu, MenuItem, Stack, Switch, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { holdingsQueryKey } from "./ClientHoldingsPanel";
import {
  closureRule, isRedemption, parseOptionalAmount, portfolioChangesApi, type ActionCode, type Area, type AreaCode, type PortfolioAccess,
  type ProductOption, type ReviewChanges, type Section, type SectionAction, type SectionInput, type StopSource,
} from "./changesApi";
import { changesKeys } from "./changesQueries";
import { clientHoldingsApi, formatAmount, formatMoney, type HoldingRow } from "./holdingsApi";

interface Picked { id: number; name: string; provider: string; categoryId?: number; }
interface DraftSection {
  key: number; area: Area; existing: string; product: Picked | null; manual: boolean; manualName: string;
  categoryId: string; amount: string; reason: string; evidence: string;
  /** "" = change / switch. `stop` is "SOURCE:id" of the SIP to stop, or "" when none is chosen. */
  action: SectionAction; stop: string;
  /** The cancelled task this section retries (kept so the link survives a save). */
  retryOf?: number | null;
}
type FieldErrors = Partial<Record<"product" | "existing" | "stop" | "category" | "amount" | "reason" | "evidence", string>>;

const NONE = "none";
const CHANGE = "change"; // the select's value for the default "Change / switch" (sent as "")
const DEFAULT_ACTION_LABELS: Record<ActionCode, string> = {
  PARTIAL_REDEMPTION: "Partial Redemption / Partial Exit", FULL_REDEMPTION: "Full Redemption / Full Exit", SIP_STOP: "SIP Stop / Mandate Cancellation",
};
const SOURCE_LABEL: Record<StopSource, string> = { BASELINE_MANDATE: "Baseline mandate", EXECUTED_TASK: "Executed task" };
let nextKey = 1;

function fromSaved(s: Section, areas: Area[]): DraftSection {
  const manual = !s.product && s.manual_product_name !== "";
  return {
    key: nextKey++, area: areas.find((a) => a.code === s.area) ?? { code: s.area, label: s.area_label, asset_class: "INVESTMENT", value_bearing: false, closure: "none" },
    existing: s.existing ? String(s.existing.position_id) : NONE,
    product: s.product ? { id: s.product.id, name: s.product.name, provider: s.product.provider } : null,
    manual, manualName: s.manual_product_name, categoryId: String(s.category.id), amount: s.amount ?? "", reason: s.reason, evidence: s.evidence_reference,
    action: s.action ?? "", stop: s.stop_target ? `${s.stop_target.source}:${s.stop_target.id}` : "", retryOf: s.retry_of_task_id ?? null,
  };
}

const productLabel = (p: { name: string; provider: string }) => (p.provider ? `${p.name} — ${p.provider}` : p.name);

function validate(s: DraftSection): FieldErrors {
  const e: FieldErrors = {};
  if (s.action === "SIP_STOP") { if (!s.stop) e.stop = "Choose the SIP to stop."; }
  else if (isRedemption(s.action)) { if (s.existing === NONE) e.existing = "Choose the existing product to redeem."; }
  else if (s.manual ? !s.manualName.trim() : !s.product) e.product = s.manual ? "Enter the product name." : "Choose a product or enter one manually.";
  if (!s.categoryId) e.category = "Choose a Product Category.";
  if (s.action !== "SIP_STOP" && parseOptionalAmount(s.amount) === undefined) e.amount = "Enter a number such as 25000 or 25000.50, or leave it empty.";
  if (!s.reason.trim()) e.reason = "Reason for Change is required.";
  if (!s.evidence.trim()) e.evidence = "Reference / Evidence is required.";
  return e;
}

function SectionEditor({ s, clientId, onChange, onRemove, errors, actionLabels }: {
  s: DraftSection; clientId: number; onChange: (patch: Partial<DraftSection>) => void; onRemove: () => void; errors: FieldErrors;
  actionLabels: Partial<Record<ActionCode, string>>;
}) {
  const holdings = useQuery({ queryKey: holdingsQueryKey(clientId), queryFn: () => clientHoldingsApi.get(clientId), retry: false });
  const rule = closureRule(s.area);
  // A loan can appear as two rows (sanctioned and outstanding): offer each position once, preferring the row of this area's kind.
  const kindWanted = s.area.code === "LOAN_SANCTIONED" ? "LOAN_SANCTIONED" : s.area.code === "LOAN_OUTSTANDING" ? "LOAN_OUTSTANDING" : null;
  const byPosition = new Map<number, HoldingRow>();
  for (const r of (holdings.data?.rows ?? []).filter((x) => x.asset_class === s.area.asset_class)) {
    const seen = byPosition.get(r.position_id);
    if (!seen || (kindWanted && r.value_kind === kindWanted && seen.value_kind !== kindWanted)) byPosition.set(r.position_id, r);
  }
  const rows = [...byPosition.values()];
  const redeem = isRedemption(s.action);
  const stopping = s.action === "SIP_STOP";
  const actions = s.area.actions ?? [];
  const commitments = (holdings.data?.sip_monthly ?? []).flatMap((m) => m.commitments.map((c) => ({
    value: `${c.source}:${c.id}`,
    label: `${m.product.name} — ${c.amount === null ? "Amount unavailable" : `${formatMoney(c.amount)}/month`} (${SOURCE_LABEL[c.source]})`,
  })));
  const categories = useQuery({ queryKey: changesKeys.categories, queryFn: portfolioChangesApi.categories });
  const [q, setQ] = useState("");
  const products = useQuery({ queryKey: changesKeys.products(q), queryFn: () => portfolioChangesApi.products(q), enabled: !s.manual });
  const options: Picked[] = (products.data ?? []).map((p: ProductOption) => ({ id: p.id, name: p.name, provider: p.provider, categoryId: p.category.id }));
  if (s.product && !options.some((o) => o.id === s.product?.id)) options.unshift(s.product);
  return (
    <Box component="section" aria-label={s.area.label} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
      <Stack spacing={2}>
        <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <Typography variant="h3" component="h3">{s.area.label}</Typography>
            {s.retryOf != null && <Chip size="small" color="info" variant="outlined" label={`Retry of task #${s.retryOf}`} />}
          </Stack>
          <Button color="warning" onClick={onRemove}>Remove section</Button>
        </Stack>
        {actions.length > 0 && (
          <TextField select label="Action" value={s.action || CHANGE}
            onChange={(e) => {
              const v = e.target.value === CHANGE ? "" : (e.target.value as ActionCode);
              // Leaving the change / switch form drops what only that form uses.
              onChange({
                action: v, stop: "",
                ...(v ? { product: null, manual: false, manualName: "", existing: NONE } : {}),
                ...(v === "SIP_STOP" ? { amount: "" } : {}),
              });
            }}
            helperText={redeem ? "Nothing changes in the holdings until Operations executes the redemption."
              : stopping ? "Stopping a SIP stops future monthly contributions; it does not reduce the accumulated investment." : undefined}>
            <MenuItem value={CHANGE}>Change / switch</MenuItem>
            {actions.map((a) => <MenuItem key={a} value={a}>{actionLabels[a] ?? DEFAULT_ACTION_LABELS[a]}</MenuItem>)}
          </TextField>
        )}
        {!stopping && (redeem || rule !== "none") && <TextField select label="Existing Product" value={redeem && s.existing === NONE ? "" : s.existing} onChange={(e) => onChange({ existing: e.target.value })}
          error={!!errors.existing}
          helperText={errors.existing ?? (redeem ? "Required. The client's current verified holding that is being redeemed."
            : rule === "optional"
              ? "Optional. From the client's current verified holdings of this kind; Operations may record how the existing one is closed, or leave it untouched."
              : "From the client's current verified holdings of this kind. Operations records whether it is closed Full or Partial.")}>
          {!redeem && <MenuItem value={NONE}>No Existing Product</MenuItem>}
          {rows.map((r) => (
            <MenuItem key={r.position_id} value={String(r.position_id)}>
              {r.product.name} — {r.identifier_kind} {r.identifier_value} — {formatAmount(r.value)}
            </MenuItem>
          ))}
        </TextField>}
        {stopping && (
          <TextField select label="SIP to stop" value={commitments.some((c) => c.value === s.stop) ? s.stop : ""}
            onChange={(e) => onChange({ stop: e.target.value })} error={!!errors.stop}
            helperText={errors.stop ?? "The client's active monthly SIP commitments."}>
            {commitments.map((c) => <MenuItem key={c.value} value={c.value}>{c.label}</MenuItem>)}
          </TextField>
        )}
        {!redeem && !stopping && <Stack spacing={1}>
          <FormControlLabel label="Enter the product name manually" control={<Switch checked={s.manual}
            onChange={(e) => onChange({ manual: e.target.checked })} />} />
          {s.manual
            ? <TextField label="Recommended / New Product" value={s.manualName} onChange={(e) => onChange({ manualName: e.target.value })}
              error={!!errors.product} helperText={errors.product ?? "A manually entered product is stored on this proposal only; it never creates a Product Master record."} />
            : (
              <Autocomplete<Picked> options={options} value={s.product} filterOptions={(x) => x} getOptionLabel={productLabel}
                isOptionEqualToValue={(a, b) => a.id === b.id} loading={products.isFetching}
                onInputChange={(_, v, reason) => { if (reason === "input") setQ(v); }}
                onChange={(_, v) => onChange({ product: v, ...(v?.categoryId && !s.categoryId ? { categoryId: String(v.categoryId) } : {}) })}
                renderInput={(params) => <TextField {...params} label="Recommended / New Product" error={!!errors.product}
                  helperText={errors.product ?? "Search the central Product Master."} />} />
            )}
        </Stack>}
        <TextField select label="Product Category" value={s.categoryId} onChange={(e) => onChange({ categoryId: e.target.value })}
          error={!!errors.category} helperText={errors.category ?? "This is the product category, not the SIP / Lump Sum area."}>
          {(categories.data ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
        </TextField>
        {!stopping && <TextField label="Amount" value={s.amount} onChange={(e) => onChange({ amount: e.target.value })} error={!!errors.amount}
          helperText={errors.amount ?? (redeem ? "Optional and indicative; Operations records the actual redemption amount. Leave empty if unavailable (it is never treated as zero)."
            : "Optional. Leave empty if the amount is unavailable (it is never treated as zero).")} />}
        <TextField label="Reason for Change" value={s.reason} onChange={(e) => onChange({ reason: e.target.value })} multiline minRows={2}
          error={!!errors.reason} helperText={errors.reason} />
        <TextField label="Reference / Evidence" value={s.evidence} onChange={(e) => onChange({ evidence: e.target.value })}
          error={!!errors.evidence} helperText={errors.evidence ?? "Statement, CAS, e-mail, call note..."} />
      </Stack>
    </Box>
  );
}

export function ChangeSectionsEditor({ review, access }: { review: ReviewChanges; access: PortfolioAccess }) {
  const qc = useQueryClient();
  const rev = review.current_revision;
  const [sections, setSections] = useState<DraftSection[]>(() => rev.sections.map((s) => fromSaved(s, access.areas)));
  const [noChange, setNoChange] = useState(rev.confirms_no_change);
  const [notes, setNotes] = useState(rev.notes);
  const [errors, setErrors] = useState<Record<number, FieldErrors>>({});
  const [topError, setTopError] = useState("");
  const [menu, setMenu] = useState<HTMLElement | null>(null);

  const patch = (key: number, p: Partial<DraftSection>) => setSections((all) => all.map((s) => (s.key === key ? { ...s, ...p } : s)));
  const toInput = (s: DraftSection): SectionInput => {
    const stopping = s.action === "SIP_STOP";
    const redeem = isRedemption(s.action);
    const [stopSource, stopId] = stopping ? s.stop.split(":") : ["", ""];
    return {
      area: s.area.code as AreaCode,
      existing_position_id: stopping || (!redeem && (closureRule(s.area) === "none" || s.existing === NONE)) ? null : Number(s.existing),
      product_id: redeem || stopping || s.manual ? null : s.product?.id ?? null,
      manual_product_name: !redeem && !stopping && s.manual ? s.manualName.trim() : "",
      category_id: Number(s.categoryId), amount: stopping ? null : parseOptionalAmount(s.amount) ?? null, reason: s.reason.trim(),
      evidence_reference: s.evidence.trim(), action: s.action, stop_source: stopping ? (stopSource as StopSource) : "", stop_id: stopping ? Number(stopId) : null,
      ...(s.retryOf != null ? { retry_of_task_id: s.retryOf } : {}),
    };
  };
  const body = () => ({ revision_version: rev.version, notes, confirms_no_change: noChange, sections: noChange ? [] : sections.map(toInput) });

  const done = (data: ReviewChanges) => {
    qc.setQueryData(changesKeys.review(review.review_id), data);
    return Promise.all([qc.invalidateQueries({ queryKey: ["portfolio-review", review.review_id] }),
      qc.invalidateQueries({ queryKey: ["portfolio-review-queue"] })]);
  };
  const save = useMutation({ mutationFn: () => portfolioChangesApi.saveDraft(review.review_id, body()), onSuccess: done });
  const submit = useMutation({
    mutationFn: async () => {
      const saved = await portfolioChangesApi.saveDraft(review.review_id, body());
      return portfolioChangesApi.submit(review.review_id, { review_version: saved.review_version, notes, confirms_no_change: noChange });
    },
    onSuccess: done,
  });

  /** Returns true when the proposal is complete enough to send. */
  function check(forSubmit: boolean): boolean {
    const found: Record<number, FieldErrors> = {};
    for (const s of noChange ? [] : sections) {
      const e = validate(s);
      if (Object.keys(e).length) found[s.key] = e;
    }
    setErrors(found);
    let top = "";
    if (noChange && !notes.trim()) top = "Nothing Changes needs a reason.";
    else if (forSubmit && !noChange && sections.length === 0) top = "Add at least one product change, or choose Nothing Changes.";
    setTopError(top);
    return !top && Object.keys(found).length === 0;
  }
  const error = save.error ?? submit.error;
  const busy = save.isPending || submit.isPending;
  const add = (area: Area) => {
    setMenu(null);
    setSections((all) => [...all, {
      key: nextKey++, area, existing: NONE, product: null, manual: false, manualName: "", categoryId: "", amount: "", reason: "", evidence: "", action: "", stop: "",
    }]);
  };

  return (
    <Stack spacing={2}>
      <Typography variant="body2" color="text.secondary">
        Nothing official changes until an Admin accepts the whole proposal and Operations executes each change.
      </Typography>
      {sections.map((s) => (
        <SectionEditor key={s.key} s={s} clientId={review.client_id} errors={errors[s.key] ?? {}} actionLabels={access.action_labels ?? {}} onChange={(p) => patch(s.key, p)}
          onRemove={() => setSections((all) => all.filter((x) => x.key !== s.key))} />
      ))}
      <Box>
        <Button variant="outlined" disabled={noChange} aria-haspopup="menu" onClick={(e) => setMenu(e.currentTarget)}>Add Another Product</Button>
        <Menu anchorEl={menu} open={!!menu} onClose={() => setMenu(null)}>
          {access.areas.map((a) => <MenuItem key={a.code} onClick={() => add(a)}>{a.label}</MenuItem>)}
        </Menu>
      </Box>
      <Box component="section" aria-label="Nothing Changes" sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
        <Typography variant="h3" component="h3">Nothing Changes</Typography>
        <FormControlLabel label="Nothing Changes — I confirm the client's portfolio stays as it is"
          control={<Checkbox checked={noChange} disabled={sections.length > 0} onChange={(e) => setNoChange(e.target.checked)} />} />
        {sections.length > 0 && <Typography variant="caption" color="text.secondary" display="block">Remove all product sections to choose Nothing Changes; it cannot be combined with them.</Typography>}
        <TextField fullWidth sx={{ mt: 1 }} label={noChange ? "Reason for Nothing Changes" : "Notes for the reviewers (optional)"} value={notes}
          onChange={(e) => setNotes(e.target.value)} multiline minRows={2} error={!!topError && noChange && !notes.trim()} />
      </Box>
      {topError && <Alert severity="warning">{topError}</Alert>}
      <ApiErrorAlert error={error} />
      {save.isSuccess && !error && <Alert severity="success">Draft saved.</Alert>}
      <Stack direction="row" spacing={1}>
        <Button variant="outlined" disabled={busy} onClick={() => { if (check(false)) save.mutate(); }}>Save Draft</Button>
        <Button variant="contained" disabled={busy || !review.capabilities.can_submit} onClick={() => { if (check(true)) submit.mutate(); }}>Submit</Button>
      </Stack>
    </Stack>
  );
}
