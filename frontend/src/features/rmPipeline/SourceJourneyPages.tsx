import { Alert, Box, Chip, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";

import { sourceJourneyApi } from "../../api/endpoints";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import type { ProductTotal, SourceAnalyticsRow } from "../../api/types";

const STEP_LABEL: Record<string, string> = {
  SUBMITTED: "Submitted", ASSIGNED: "Assigned to RM", FIRST_CALL: "First call", CALL: "Call", INTERESTED: "Marked Interested",
  FINANCE_GOAL: "Finance goal recorded", FOLLOWUP_SET: "Follow-up set", PROPOSED: "Product proposed", PRODUCT_RESPONSE: "Client's answer on a product",
  NOT_INTERESTED_REQUESTED: "Not Interested requested", CLOSURE_REJECTED: "Not Interested rejected", REQUEST_OPENED: "Processing request opened",
  CONVERTED: "Converted to client", FIRST_VERIFIED_BUSINESS: "First verified business",
};
const inr = (v: string) => `₹${Number(v).toLocaleString("en-IN")}`;

/** Amounts are shown per product with their own basis. They are never added across products. */
function ProductTotals({ rows, caption }: { rows: ProductTotal[]; caption: string }) {
  if (!rows.length) return <Typography variant="body2" color="text.secondary">None verified yet.</Typography>;
  return (
    <Box component="table" aria-label={caption} sx={{ borderCollapse: "collapse", "& td, & th": { textAlign: "left", p: 0.75, borderBottom: 1, borderColor: "divider" } }}>
      <thead><tr><th>Product</th><th>Verified events</th><th>Amount</th><th>Basis</th></tr></thead>
      <tbody>{rows.map((r) => <tr key={`${r.product}${r.basis}`}><td>{r.product}</td><td>{r.events}</td><td>{inr(r.amount)}</td><td>{r.basis}</td></tr>)}</tbody>
    </Box>
  );
}

/** DM / Admin only, read-only: a lead's path from submission to first verified business. */
export function SourceJourneyPage() {
  const id = Number(useParams().id);
  const q = useQuery({ queryKey: ["source-journey", id], queryFn: () => sourceJourneyApi.journey(id), enabled: id > 0 });
  if (q.isError) return <ApiErrorAlert error={q.error} />;
  const j = q.data;
  if (!j) return <Typography>Loading…</Typography>;
  const first = j.first_verified_business;
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Source journey · {j.ref}</Typography>
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        <Chip label={`Source: ${j.source ?? "unknown"}`} />{j.campaign && <Chip label={`Campaign: ${j.campaign}`} />}
        <Chip label={`DM: ${j.dm_employee}`} />{j.current_rm && <Chip label={`RM: ${j.current_rm}`} />}
        {j.client_relationship_id && <Chip color="success" label={`Client: ${j.client_relationship_id}`} />}
      </Stack>
      <Alert severity="info">{j.note}</Alert>
      <Paper variant="outlined" sx={{ p: 2 }} aria-label="First verified business">
        <Typography variant="h3" component="h2">First verified business</Typography>
        {first ? (
          <Typography>{first.product} · {inr(first.amount)} ({first.basis}) · <DateTimeText value={first.date} /> · {first.route === "TRANSACTION" ? "verified transaction" : "verified sourcing evidence"}{first.reference ? ` · ref ${first.reference}` : ""}</Typography>
        ) : <Typography color="text.secondary">No verified business yet. A proposal, an Interested answer or a request is not business.</Typography>}
        {j.verified_business.reversed_events > 0 && <Typography variant="body2" color="warning.main">{j.verified_business.reversed_events} reversed or voided event(s) are not counted.</Typography>}
      </Paper>
      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="h3" component="h2">Verified business by product</Typography>
        <ProductTotals rows={j.verified_business.by_product} caption="Verified business by product" />
        {j.verified_business.subsequent.length > 0 && <Typography variant="body2" sx={{ mt: 1 }}>{j.verified_business.subsequent.length} later verified event(s) after the first.</Typography>}
      </Paper>
      <Typography variant="h3" component="h2">Timeline</Typography>
      {j.steps.map((s, i) => (
        <Paper key={i} variant="outlined" sx={{ p: 1.5 }}>
          <Typography variant="subtitle2">{STEP_LABEL[s.step] ?? s.step}</Typography>
          <Typography variant="body2" color="text.secondary">{s.at ? <DateTimeText value={String(s.at)} /> : "—"}</Typography>
        </Paper>
      ))}
    </Stack>
  );
}

const DIMS = ["source", "campaign", "dm_employee", "rm", "product", "month"] as const;
const PAGE_SIZE = 25;

export function SourceAnalyticsPage() {
  const [dim, setDim] = useState<(typeof DIMS)[number]>("source");
  const [start, setStart] = useState(""); const [end, setEnd] = useState(""); const [source, setSource] = useState("");
  const [page, setPage] = useState(0);
  const q = useQuery({
    queryKey: ["source-analytics", dim, start, end, source, page],
    queryFn: () => sourceJourneyApi.analytics(dim, { start, end, source, page: page + 1, page_size: PAGE_SIZE }),
  });
  const reset = () => setPage(0);
  const columns: Column<SourceAnalyticsRow>[] = [
    { key: "key", header: "Group", render: (r) => r.key },
    ...(["leads", "assigned", "contacted", "interested", "product_proposals", "converted", "first_verified_business", "reversed_events"] as const)
      .map((k) => ({ key: k, header: k.replace(/_/g, " "), render: (r: SourceAnalyticsRow) => r[k] })),
    { key: "days", header: "Avg days to first business", render: (r) => r.avg_days_lead_to_first_business ?? "—" },
    { key: "first", header: "First business dates", render: (r) => (r.first_business_date_earliest ? `${r.first_business_date_earliest} to ${r.first_business_date_latest}` : "—") },
    { key: "byp", header: "First business, per product", render: (r) => (r.first_business_by_product.length ? r.first_business_by_product.map((p) => `${p.product} ${inr(p.amount)} (${p.basis}, ${p.events})`).join("; ") : "—") },
    { key: "all", header: "All verified, per product", render: (r) => (r.all_verified_by_product.length ? r.all_verified_by_product.map((p) => `${p.product} ${inr(p.amount)} (${p.basis}, ${p.events})`).join("; ") : "—") },
  ];
  return (
    <Stack spacing={2}>
      <Box><Typography variant="h2" component="h1">Lead source funnel</Typography>
        <Typography color="text.secondary">{q.data?.note ?? "Funnel counts by lead cohort. Not marketing ROI."}</Typography></Box>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        <TextField select size="small" label="Group by" value={dim} onChange={(e) => { reset(); setDim(e.target.value as typeof dim); }} sx={{ minWidth: 200 }}>
          {DIMS.map((d) => <MenuItem key={d} value={d}>{d.replace(/_/g, " ")}</MenuItem>)}
        </TextField>
        <TextField size="small" type="date" label="Leads from" value={start} onChange={(e) => { reset(); setStart(e.target.value); }} slotProps={{ inputLabel: { shrink: true } }} />
        <TextField size="small" type="date" label="Leads to" value={end} onChange={(e) => { reset(); setEnd(e.target.value); }} slotProps={{ inputLabel: { shrink: true } }} />
        <TextField size="small" label="Source code" value={source} onChange={(e) => { reset(); setSource(e.target.value); }} />
      </Stack>
      <Alert severity="info">Amounts are shown per product with their basis (SIP: monthly instalment, Lumpsum: booked amount, Insurance: annualised premium, Loan: disbursed amount). They are never added across products.</Alert>
      {q.isError && <ApiErrorAlert error={q.error} />}
      <DataTable caption="Source funnel" columns={columns} rows={q.data?.rows ?? []} getRowId={(r) => r.key} loading={q.isLoading}
        total={q.data?.total_rows ?? 0} page={page} onPageChange={setPage} emptyMessage="No leads in this cohort." />
    </Stack>
  );
}
