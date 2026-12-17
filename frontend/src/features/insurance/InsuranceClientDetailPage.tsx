/** One Insurance client: details, linked prospect, policies, call history (4 Nov 2026) and
 * append-only history. */
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Link, MenuItem, Paper, Stack,
  TextField, Typography,
} from "@mui/material";
import { useState } from "react";
import { Link as RouterLink, useNavigate, useParams } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { useProspects } from "./queries";
import type { InsuranceClient, InsurancePolicy } from "./clientPolicyApi";
import { CLIENT_EVENT_LABEL, formatAmount, formatDate, isVersionConflict } from "./clientPolicyLabels";
import {
  useInsuranceClient, useInsuranceClientHistory, useInsurancePolicies, useLinkInsuranceClientProspect,
  useReloadInsuranceClient, useSetInsuranceClientActive, useUnlinkInsuranceClientProspect,
} from "./clientPolicyQueries";
import {
  ActiveChip, ConfirmDialog, Facts, HistoryList, PageLoading, PolicyStatusChip, RenewalChip, SuccessNote, useDebounced,
} from "./ClientPolicyShared";
import { ClientCallLogSection } from "./ClientCallLog";
import { IdentityLinkSection } from "./IdentityLink";
import { AssignClientDialog } from "./AssignClientDialog";
import { InsuranceClientFormDialog } from "./InsuranceClientFormDialog";
import { useCanChooseResponsible } from "./ResponsibleEmployeeField";
import { PolicyFormDialog } from "./PolicyFormDialog";

/** Only CONVERTED prospects can be linked; the prospect itself is never changed. */
function LinkProspectDialog({ client, onClose, onLinked }: {
  client: InsuranceClient; onClose: () => void; onLinked: (c: InsuranceClient) => void;
}) {
  const [q, setQ] = useState("");
  const [chosen, setChosen] = useState("");
  const search = useDebounced(q.trim());
  const prospects = useProspects({ status: "CONVERTED", q: search || undefined, page: 1 });
  const link = useLinkInsuranceClientProspect(client.id);
  const reload = useReloadInsuranceClient(client.id);
  const rows = prospects.data?.results ?? [];
  const conflict = isVersionConflict(link.error);

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="link-title">
      <DialogTitle id="link-title">Link a converted prospect</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography color="text.secondary">
            Only prospects with status Converted are listed. Linking records where this client came from; the prospect is not changed.
          </Typography>
          <TextField size="small" label="Search prospect name or serial" value={q} onChange={(e) => setQ(e.target.value)} />
          {prospects.isError && <ApiErrorAlert error={prospects.error} />}
          <TextField select size="small" label="Converted prospect" value={chosen} onChange={(e) => setChosen(e.target.value)}
            disabled={prospects.isLoading} helperText={!prospects.isLoading && rows.length === 0 ? "No converted prospects match." : undefined}>
            {rows.map((p) => <MenuItem key={p.id} value={String(p.id)}>{p.serial} · {p.name}</MenuItem>)}
          </TextField>
          {conflict ? (
            <Alert severity="warning" role="alert"
              action={<Button color="inherit" size="small" onClick={() => { reload(); onClose(); }}>Reload latest version</Button>}>
              This client was changed by someone else. Reload, then try again.
            </Alert>
          ) : <ApiErrorAlert error={link.error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!chosen || link.isPending || conflict}
          onClick={() => link.mutate({ version: client.version, prospect: Number(chosen) }, { onSuccess: onLinked })}>
          Link prospect
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export function InsuranceClientDetailPage() {
  const id = Number(useParams().id);
  const navigate = useNavigate();
  const client = useInsuranceClient(id);
  const history = useInsuranceClientHistory(id);
  const policies = useInsurancePolicies({ client: id, page: 1 }, Number.isInteger(id) && id > 0);
  const setActive = useSetInsuranceClientActive(id);
  const unlink = useUnlinkInsuranceClientProspect(id);
  const isManager = useCanChooseResponsible();
  const [dialog, setDialog] = useState<"edit" | "active" | "link" | "unlink" | "policy" | "assign" | null>(null);
  const [done, setDone] = useState<string | null>(null);

  if (client.isLoading) return <PageLoading label="Loading client" />;
  if (client.isError || !client.data) {
    return (
      <Stack spacing={2}>
        <ApiErrorAlert error={client.error ?? new Error("missing")} />
        <Button component={RouterLink} to="/insurance/clients" sx={{ alignSelf: "flex-start" }}>Back to Insurance clients</Button>
      </Stack>
    );
  }
  const c = client.data;
  const open = (next: typeof dialog) => { setActive.reset(); unlink.reset(); setDone(null); setDialog(next); };

  const columns: Column<InsurancePolicy>[] = [
    { key: "number", header: "Policy number", render: (p) => <strong>{p.current_term?.policy_number ?? "—"}</strong> },
    { key: "insurer", header: "Insurance company", render: (p) => p.company.name },
    { key: "type", header: "Type", render: (p) => p.insurance_type_display },
    { key: "premium", header: "Annual premium", render: (p) => formatAmount(p.current_term?.premium_amount) },
    { key: "expiry", header: "Expiry", render: (p) => formatDate(p.current_term?.expiry_date) },
    { key: "status", header: "Status", render: (p) => <PolicyStatusChip status={p.status} /> },
    { key: "renewal", header: "Renewal", render: (p) => <RenewalChip status={p.renewal_status} /> },
    { key: "open", header: "", render: (p) => <Button size="small" onClick={() => navigate(`/insurance/policies/${p.id}`)} aria-label={`Open policy ${p.current_term?.policy_number ?? p.id}`}>Open</Button> },
  ];

  return (
    <Stack spacing={2}>
      <Link component={RouterLink} to="/insurance/clients" sx={{ alignSelf: "flex-start" }}>← Insurance clients</Link>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ justifyContent: "space-between", alignItems: { md: "center" } }}>
        <Box>
          <Typography variant="h2" component="h1">{c.name}</Typography>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <ActiveChip active={c.is_active} />
            <Typography color="text.secondary">{c.active_policy_count} active {c.active_policy_count === 1 ? "policy" : "policies"}</Typography>
          </Stack>
        </Box>
        <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap" }}>
          <Button variant="outlined" onClick={() => open("edit")}>Edit client</Button>
          {isManager && <Button variant="outlined" onClick={() => open("assign")}>Assign to employee</Button>}
          {c.is_active && <Button variant="contained" onClick={() => open("policy")}>Add policy</Button>}
          <Button color={c.is_active ? "warning" : "primary"} onClick={() => open("active")}>{c.is_active ? "Deactivate" : "Reactivate"}</Button>
        </Stack>
      </Stack>
      <SuccessNote message={done} onClose={() => setDone(null)} />
      <Paper sx={{ p: 2 }}>
        <Facts rows={[
          ["Mobile", c.mobile],
          ["Email", c.email || "—"],
          ["Address", c.address || "—"],
          ["Business RM", c.original_business_rm
            ? `${c.original_business_rm.full_name}${c.first_business_received_on ? ` (first business ${formatDate(c.first_business_received_on)})` : ""}`
            : "—"],
          ["Responsible", c.responsible_employee?.full_name ?? "—"],
          ["Remarks", c.remarks || "—"],
          ["Linked prospect", c.source_prospect ? (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }} component="span">
              <Link component={RouterLink} to={`/insurance/prospects/${c.source_prospect.id}`}>{c.source_prospect.serial} · {c.source_prospect.name}</Link>
              <Button size="small" onClick={() => open("unlink")}>Unlink</Button>
            </Stack>
          ) : (
            <Button size="small" onClick={() => open("link")} sx={{ p: 0, minWidth: 0 }}>Link a converted prospect</Button>
          )],
          ["Created", <span key="c">{c.created_by_name ?? "—"}, <DateTimeText value={c.created_at} /></span>],
          ["Last updated", <span key="u">{c.updated_by_name ?? "—"}, <DateTimeText value={c.updated_at} /></span>],
        ]} />
      </Paper>
      <Box>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Policies</Typography>
        {policies.isError && <ApiErrorAlert error={policies.error} />}
        <Box sx={{ overflowX: "auto" }}>
          <DataTable caption={`Policies of ${c.name}`} columns={columns} rows={policies.data?.results ?? []} getRowId={(p) => p.id}
            loading={policies.isLoading} total={policies.data?.count ?? 0} page={0} onPageChange={() => undefined}
            emptyMessage={c.is_active ? "No policies yet. Add one with Add policy." : "No policies."} />
        </Box>
      </Box>
      {/* 5 Nov 2026: the "Business received from RMs" section is no longer shown on the client page. */}
      <IdentityLinkSection client={c} />
      <ClientCallLogSection client={c} />
      <HistoryList label="Client history" rows={history.data} eventLabels={CLIENT_EVENT_LABEL} loading={history.isLoading} error={history.error} />

      {dialog === "edit" && (
        <InsuranceClientFormDialog client={c} onClose={() => setDialog(null)} onSaved={() => { setDialog(null); setDone("Client saved."); }} />
      )}
      {dialog === "assign" && (
        <AssignClientDialog client={c} onClose={() => setDialog(null)}
          onAssigned={(saved) => { setDialog(null); setDone(`Assigned to ${saved.responsible_employee?.full_name ?? "the employee"}. The client may no longer appear in your own lists.`); }} />
      )}
      {dialog === "policy" && (
        <PolicyFormDialog client={c} onClose={() => setDialog(null)} onSaved={(p) => navigate(`/insurance/policies/${p.id}`)} />
      )}
      {dialog === "link" && (
        <LinkProspectDialog client={c} onClose={() => setDialog(null)} onLinked={() => { setDialog(null); setDone("Prospect linked."); }} />
      )}
      {dialog === "unlink" && c.source_prospect && (
        <ConfirmDialog title="Unlink the prospect?" confirmLabel="Unlink" pending={unlink.isPending} error={unlink.error}
          onClose={() => setDialog(null)}
          onConfirm={() => unlink.mutate({ version: c.version }, { onSuccess: () => { setDialog(null); setDone("Prospect unlinked."); } })}>
          {c.source_prospect.serial} · {c.source_prospect.name} will no longer be shown as this client's source. The prospect is not changed, and the link stays in the history.
        </ConfirmDialog>
      )}
      {dialog === "active" && (
        <ConfirmDialog title={c.is_active ? `Deactivate ${c.name}?` : `Reactivate ${c.name}?`}
          confirmLabel={c.is_active ? "Deactivate" : "Reactivate"} danger={c.is_active}
          pending={setActive.isPending} error={setActive.error} onClose={() => setDialog(null)}
          onConfirm={() => setActive.mutate({ version: c.version, active: !c.is_active }, {
            onSuccess: (saved) => { setDialog(null); setDone(saved.is_active ? "Client reactivated." : "Client deactivated."); },
          })}>
          {c.is_active
            ? (c.active_policy_count > 0
              ? `This client has ${c.active_policy_count} active ${c.active_policy_count === 1 ? "policy" : "policies"}; the server will refuse until they are lapsed or cancelled.`
              : "No new policies can be added for an inactive client. Nothing is deleted.")
            : "The client can receive new policies again."}
        </ConfirmDialog>
      )}
    </Stack>
  );
}
