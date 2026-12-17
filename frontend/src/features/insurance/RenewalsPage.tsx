/** Renewal Policies: which clients' insurance is Renewed, still Pending, or Declined.
 * Outcome (renewed / pending / declined) is kept separate from the policy lifecycle status
 * (active / lapsed / cancelled). Dates are the server's IST business dates.
 * Renewal follow-up never uses the Prospect follow-up feature (approved decision). */
import { Box, Button, Chip, MenuItem, Paper, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { SummaryTiles } from "../../components/SummaryTiles";
import type { InsurancePolicy, RenewalBucket, RenewalFilter } from "./clientPolicyApi";
import { RENEWAL_BUCKETS, expiryText, formatAmount, formatDate, isMonth } from "./clientPolicyLabels";
import { useInsurancePolicies, useRenewalSummary } from "./clientPolicyQueries";
import { PolicyStatusChip, RenewalChip } from "./ClientPolicyShared";

function monthLabel(value: string): string {
  if (!isMonth(value)) return value;
  const [year, month] = value.split("-").map(Number);
  return new Intl.DateTimeFormat("en-IN", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, 1)));
}

const VIEW_LABEL: Record<RenewalFilter, string> = { pending: "Pending", declined: "Declined", renewed: "Renewed" };

export function RenewalsPage() {
  const navigate = useNavigate();
  const [monthInput, setMonthInput] = useState("");
  const month = isMonth(monthInput) ? monthInput : "";
  const summary = useRenewalSummary(month);
  const s = summary.data;
  const today = s?.as_of;
  const [view, setView] = useState<RenewalFilter>("pending");
  const [bucket, setBucket] = useState<RenewalBucket | "">("");
  const [page, setPage] = useState(0);
  const list = useInsurancePolicies({
    renewal: view, page: page + 1,
    bucket: view === "pending" && bucket ? bucket : undefined,
    month: view === "renewed" ? (month || s?.month) : undefined,
  }, view !== "renewed" || !!(month || s?.month));

  const base: Column<InsurancePolicy>[] = [
    { key: "client", header: "Client", render: (p) => <strong>{p.client.name}</strong> },
    { key: "number", header: "Policy number", render: (p) => p.current_term?.policy_number ?? "—" },
    { key: "company", header: "Insurance company", render: (p) => p.company.name },
    { key: "type", header: "Insurance type", render: (p) => p.insurance_type_display },
  ];
  const responsible: Column<InsurancePolicy> = { key: "responsible", header: "Responsible", render: (p) => p.responsible_employee?.full_name ?? "—" };
  const open: Column<InsurancePolicy> = { key: "open", header: "", render: (p) => <Button size="small" onClick={() => navigate(`/insurance/policies/${p.id}`)} aria-label={`Open policy ${p.current_term?.policy_number ?? p.id}`}>Open</Button> };
  const columns: Record<RenewalFilter, Column<InsurancePolicy>[]> = {
    pending: [
      ...base,
      { key: "expiry", header: "Expiry", render: (p) => p.current_term ? `${formatDate(p.current_term.expiry_date)} · ${expiryText(today, p.current_term.expiry_date)}` : "—" },
      { key: "premium", header: "Annual premium", render: (p) => formatAmount(p.current_term?.premium_amount) },
      { key: "renewal", header: "Renewal status", render: (p) => <RenewalChip status={p.renewal_status} /> },
      responsible, open,
    ],
    declined: [
      ...base,
      { key: "expiry", header: "Expiry", render: (p) => formatDate(p.current_term?.expiry_date) },
      { key: "renewal", header: "Renewal status", render: (p) => <RenewalChip status={p.renewal_status} /> },
      { key: "reason", header: "Reason", render: (p) => p.renewal_declined?.reason ?? "—" },
      { key: "by", header: "Recorded", render: (p) => p.renewal_declined
        ? <span>{p.renewal_declined.declined_by_name ?? "—"}, <DateTimeText value={p.renewal_declined.declined_at} /></span> : "—" },
      { key: "status", header: "Policy status", render: (p) => <PolicyStatusChip status={p.status} /> },
      responsible, open,
    ],
    renewed: [
      ...base,
      { key: "renewal", header: "Renewal status", render: () => <RenewalChip renewed /> },
      { key: "renewedOn", header: "Renewed on", render: (p) => formatDate(p.current_term?.renewed_on) },
      { key: "term", header: "New term", render: (p) => p.current_term ? `#${p.current_term.sequence}: ${formatDate(p.current_term.start_date)} to ${formatDate(p.current_term.expiry_date)}` : "—" },
      responsible, open,
    ],
  };
  const empty: Record<RenewalFilter, string> = {
    pending: bucket ? `No pending renewals due "${RENEWAL_BUCKETS.find((b) => b.value === bucket)?.label}".` : "No pending renewals.",
    declined: "No declined renewals.",
    renewed: `No renewals completed in ${s ? monthLabel(month || s.month) : "this month"}.`,
  };
  const count: Record<RenewalFilter, number | undefined> = { pending: s?.pending_count, declined: s?.declined_count, renewed: s?.renewed_count };

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow={today ? `Insurance · as of ${formatDate(today)} (IST)` : "Insurance"} title="Renewal policies"
        subtitle="Which clients' insurance is renewed, still pending, or declined. Policy status (active, lapsed, cancelled) is shown separately."
        actions={<Button component={RouterLink} to="/insurance/renewals">Renewal cases dashboard</Button>} />
      {summary.isError && <ApiErrorAlert error={summary.error} />}
      <SummaryTiles label="Renewal outcomes" tiles={[
        { label: "Pending", value: s?.pending_count, hint: "Due within 30 days or with an open renewal case", attention: true },
        { label: "Declined", value: s?.declined_count, hint: "Client refused; reason recorded" },
        { label: `Renewed in ${s ? monthLabel(s.month) : "…"}`, value: s?.renewed_count, hint: "Renewals completed in the month" },
        { label: "Lapsed", value: s?.lapsed_count, hint: "Policy status, not an outcome" },
      ]} />
      <SummaryTiles label="Renewals due" tiles={RENEWAL_BUCKETS.map((b) => ({
        label: b.label, value: s?.buckets[b.value], hint: b.hint, attention: b.attention,
      }))} />
      <Paper sx={{ p: 2 }}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: { sm: "center" }, justifyContent: "space-between" }}>
          <Typography color="text.secondary">Renewed counts and lists use the month in which the renewal was completed. New policies are not counted.</Typography>
          <TextField size="small" type="month" label="Month" value={monthInput || s?.month || ""}
            slotProps={{ inputLabel: { shrink: true } }}
            helperText={monthInput && !isMonth(monthInput) ? "Use the format YYYY-MM." : " "}
            error={!!monthInput && !isMonth(monthInput)} onChange={(e) => { setMonthInput(e.target.value); setPage(0); }} />
        </Stack>
        <Button size="small" component={RouterLink} to="/insurance/policies?status=LAPSED" sx={{ px: 0 }}>View lapsed policies</Button>
      </Paper>
      <Box>
        <Tabs value={view} onChange={(_, next: RenewalFilter) => { setView(next); setPage(0); }} aria-label="Renewal outcome">
          {(["pending", "declined", "renewed"] as RenewalFilter[]).map((v) => (
            <Tab key={v} value={v} label={`${VIEW_LABEL[v]}${count[v] !== undefined ? ` (${count[v]})` : ""}`} />
          ))}
        </Tabs>
        {view === "pending" && (
          <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", alignItems: "center" }}>
            <TextField select size="small" label="Due" value={bucket} sx={{ minWidth: 180 }}
              onChange={(e) => { setBucket(e.target.value as RenewalBucket | ""); setPage(0); }}>
              <MenuItem value="">All pending</MenuItem>
              {RENEWAL_BUCKETS.map((b) => <MenuItem key={b.value} value={b.value}>{b.label}{s ? ` (${s.buckets[b.value]})` : ""}</MenuItem>)}
            </TextField>
            {bucket && <Chip label="Ordered by expiry date" size="small" />}
          </Stack>
        )}
        {list.isError && <ApiErrorAlert error={list.error} />}
        <Box sx={{ overflowX: "auto", mt: 1 }}>
          <DataTable caption={`Renewals: ${VIEW_LABEL[view]}`} columns={columns[view]} rows={list.data?.results ?? []} getRowId={(p) => p.id}
            loading={list.isLoading || list.isFetching} total={list.data?.count ?? 0} page={page} onPageChange={setPage}
            emptyMessage={empty[view]} />
        </Box>
      </Box>
    </Stack>
  );
}
