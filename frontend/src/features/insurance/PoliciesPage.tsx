/** All Insurance policies, filterable by status, renewal bucket, insurer and type. */
import { Box, Button, MenuItem, Stack, TextField } from "@mui/material";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import { useInsuranceOptions } from "./queries";
import type { InsurancePolicy, PolicyStatus, RenewalBucket, RenewalFilter } from "./clientPolicyApi";
import { RENEWAL_BUCKETS, formatAmount, formatDate } from "./clientPolicyLabels";
import { useInsuranceCompanies, useInsurancePolicies } from "./clientPolicyQueries";
import { PolicyStatusChip, RenewalChip, useDebounced } from "./ClientPolicyShared";
import { PolicyFormDialog } from "./PolicyFormDialog";

const BUCKET_VALUES = new Set<string>(RENEWAL_BUCKETS.map((b) => b.value));
const STATUS_VALUES = new Set<string>(["ACTIVE", "LAPSED", "CANCELLED"]);
const RENEWAL_VALUES = new Set<string>(["pending", "declined"]);

export function PoliciesPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const bucketParam = params.get("bucket") ?? "";
  const statusParam = params.get("status") ?? "";
  const bucket = (BUCKET_VALUES.has(bucketParam) ? bucketParam : "") as RenewalBucket | "";
  const status = (STATUS_VALUES.has(statusParam) ? statusParam : "") as PolicyStatus | "";
  const renewalParam = params.get("renewal") ?? "";
  const renewal = (RENEWAL_VALUES.has(renewalParam) ? renewalParam : "") as RenewalFilter | "";
  const [page, setPage] = useState(0);
  const [q, setQ] = useState("");
  const [company, setCompany] = useState("");
  const [type, setType] = useState("");
  const [creating, setCreating] = useState(false);
  const search = useDebounced(q.trim());
  const options = useInsuranceOptions();
  const companies = useInsuranceCompanies();
  const policies = useInsurancePolicies({
    page: page + 1, q: search || undefined, status: status || undefined, bucket: bucket || undefined,
    renewal: renewal || undefined,
    company: company ? Number(company) : undefined, insurance_type: type ? Number(type) : undefined,
  });
  const filtered = Boolean(search || status || bucket || renewal || company || type);

  const setParam = (name: string, value: string) => {
    setPage(0);
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next, { replace: true });
  };

  const columns: Column<InsurancePolicy>[] = [
    { key: "number", header: "Policy number", render: (p) => <strong>{p.current_term?.policy_number ?? "—"}</strong> },
    { key: "client", header: "Client", render: (p) => p.client.name },
    { key: "insurer", header: "Insurance company", render: (p) => p.company.name },
    { key: "type", header: "Type", render: (p) => p.insurance_type_display },
    { key: "premium", header: "Annual premium", render: (p) => formatAmount(p.current_term?.premium_amount) },
    { key: "expiry", header: "Expiry", render: (p) => formatDate(p.current_term?.expiry_date) },
    { key: "status", header: "Status", render: (p) => <PolicyStatusChip status={p.status} /> },
    { key: "renewal", header: "Renewal", render: (p) => <RenewalChip status={p.renewal_status} /> },
    { key: "responsible", header: "Responsible", render: (p) => p.responsible_employee?.full_name ?? "—" },
    { key: "open", header: "", render: (p) => <Button size="small" onClick={() => navigate(`/insurance/policies/${p.id}`)} aria-label={`Open policy ${p.current_term?.policy_number ?? p.id}`}>Open</Button> },
  ];

  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Insurance" title="Insurance policies" subtitle="Every policy with its current term. Renewals add a new term; earlier terms are kept."
        actions={<Button variant="contained" onClick={() => setCreating(true)}>New policy</Button>} />
      <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ flexWrap: "wrap" }}>
        <TextField size="small" label="Search client, policy number or company" value={q} sx={{ minWidth: 260 }}
          onChange={(e) => { setPage(0); setQ(e.target.value); }} />
        <TextField select size="small" label="Status" value={status} sx={{ minWidth: 150 }} onChange={(e) => setParam("status", e.target.value)}>
          <MenuItem value="">All statuses</MenuItem>
          <MenuItem value="ACTIVE">Active</MenuItem>
          <MenuItem value="LAPSED">Lapsed</MenuItem>
          <MenuItem value="CANCELLED">Cancelled</MenuItem>
        </TextField>
        <TextField select size="small" label="Renewal due" value={bucket} sx={{ minWidth: 160 }} onChange={(e) => setParam("bucket", e.target.value)}>
          <MenuItem value="">Any</MenuItem>
          {RENEWAL_BUCKETS.map((b) => <MenuItem key={b.value} value={b.value}>{b.label}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Renewal" value={renewal} sx={{ minWidth: 160 }} onChange={(e) => setParam("renewal", e.target.value)}>
          <MenuItem value="">Any</MenuItem>
          <MenuItem value="pending">Renewal pending</MenuItem>
          <MenuItem value="declined">Renewal declined</MenuItem>
        </TextField>
        <TextField select size="small" label="Insurance company" value={company} sx={{ minWidth: 170 }} onChange={(e) => { setPage(0); setCompany(e.target.value); }}>
          <MenuItem value="">All companies</MenuItem>
          {(companies.data ?? []).map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Insurance type" value={type} sx={{ minWidth: 170 }} onChange={(e) => { setPage(0); setType(e.target.value); }}>
          <MenuItem value="">All types</MenuItem>
          {(options.data?.insurance_types ?? []).map((o) => <MenuItem key={o.id} value={String(o.id)}>{o.label}</MenuItem>)}
        </TextField>
      </Stack>
      {policies.isError && <ApiErrorAlert error={policies.error} />}
      <Box sx={{ overflowX: "auto" }}>
        <DataTable caption="Insurance policies" columns={columns} rows={policies.data?.results ?? []} getRowId={(p) => p.id}
          loading={policies.isLoading || policies.isFetching} total={policies.data?.count ?? 0} page={page} onPageChange={setPage}
          emptyMessage={filtered ? "No policies match these filters." : "No policies yet. Add the first one with New policy."} />
      </Box>
      {creating && (
        <PolicyFormDialog onClose={() => setCreating(false)} onSaved={(p) => { setCreating(false); navigate(`/insurance/policies/${p.id}`); }} />
      )}
    </Stack>
  );
}
