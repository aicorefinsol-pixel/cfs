/** The Insurance verifier's work queue. Items arrive by themselves from CRM business and are
 * assigned by the system. Everything needed to decide is in the one review dialog: the CRM
 * details the RM already gave, possible records (hints only), and the actions. The server
 * enforces eligibility, independence and every rule. */
import {
  Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  Link, MenuItem, Radio, RadioGroup, Stack, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { PageHeader } from "../../components/PageHeader";
import { formatAmount, formatDate } from "./clientPolicyLabels";
import { SuccessNote } from "./ClientPolicyShared";
import { CrmLinkList } from "./IdentityLink";
import { insuranceWorkApi, type BlockingRecord, type Candidate, type WorkDetail, type WorkRow, type WorkView } from "./workApi";

const VIEW_LABEL: Record<WorkView, string> = { mine: "Assigned to me", completed: "Decided by me" };

export function InsuranceWorkPage() {
  const [view, setView] = useState<WorkView>("mine");
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const summary = useQuery({ queryKey: ["insurance", "work", "summary"], queryFn: insuranceWorkApi.summary, retry: false });
  const list = useQuery({ queryKey: ["insurance", "work", view, page], queryFn: () => insuranceWorkApi.list(view, page + 1), retry: false });
  const columns: Column<WorkRow>[] = [
    { key: "id", header: "Item", render: (r) => `#${r.id}` },
    { key: "kind", header: "Work", render: (r) => r.kind_label },
    { key: "client", header: "CRM client", render: (r) => `${r.client_code} ${r.client_name}` },
    { key: "product", header: "Product", render: (r) => r.product },
    { key: "rm", header: "RM", render: (r) => r.rm_name },
    { key: "submitted", header: "Submitted", render: (r) => <DateTimeText value={r.submitted_at} /> },
    { key: "age", header: "Waiting", render: (r) => `${r.waiting_days} d` },
    { key: "status", header: "Status", render: (r) => r.status_label },
    { key: "next", header: "Next action", render: (r) => r.next_action },
    { key: "open", header: "", render: (r) => <Button size="small" onClick={() => { setDone(null); setOpen(r.id); }} aria-label={`Open item ${r.id}`}>{view === "mine" ? "Review" : "View"}</Button> },
  ];
  return (
    <Stack spacing={2}>
      <PageHeader eyebrow="Insurance · Verification" title="Insurance work"
        subtitle="CRM insurance business arrives here by itself and is assigned to one independent verifier. A matching name or mobile number is never proof of identity." />
      {summary.data && (
        <Typography color="text.secondary">Team: {summary.data.open} open · {summary.data.unassigned} unassigned · {summary.data.legacy_open} earlier links to review</Typography>
      )}
      <SuccessNote message={done} onClose={() => setDone(null)} />
      <AccessRequests />
      <TextField select size="small" label="Show" value={view} sx={{ maxWidth: 260 }} onChange={(e) => { setPage(0); setView(e.target.value as WorkView); }}>
        {(Object.keys(VIEW_LABEL) as WorkView[]).map((v) => <MenuItem key={v} value={v}>{VIEW_LABEL[v]}</MenuItem>)}
      </TextField>
      {list.isError && <ApiErrorAlert error={list.error} />}
      <DataTable caption="Insurance work" columns={columns} rows={list.data?.results ?? []} getRowId={(r) => r.id}
        loading={list.isLoading} total={list.data?.count ?? 0} page={page} onPageChange={setPage}
        emptyMessage={view === "mine" ? "Nothing is assigned to you." : "Nothing to show."} />
      {open !== null && <WorkDialog id={open} onClose={() => setOpen(null)} onDone={(message) => { setOpen(null); setDone(message); }} />}
    </Stack>
  );
}

/** For an Insurance Manager only (the server refuses others and the block stays hidden): every
 * blocked item. A record outside the manager's own reach shows only its number and owner. */
function AccessRequests() {
  const [page, setPage] = useState(1);
  const requests = useQuery({ queryKey: ["insurance", "work", "access-requests", page], queryFn: () => insuranceWorkApi.accessRequests(page), retry: false });
  const rows = requests.data?.results ?? [];
  if (!requests.data?.count) return null;
  return (
    <Box component="section" aria-label="Blocked for record access">
      <Alert severity="warning">
        {requests.data.count} item(s) wait for record access you can give. Access lets one other verifier compare the record for that one item; responsibility for the record does not change. The person responsible for a record cannot verify it.
      </Alert>
      <Stack spacing={1} sx={{ mt: 1 }}>
        {rows.flatMap((r) => r.records.map((record) => <GrantRow key={`${r.work_item}-${record.id}`} itemId={r.work_item} waitingDays={r.waiting_days} record={record} />))}
      </Stack>
      {(requests.data.previous || requests.data.next) && (
        <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
          <Button size="small" disabled={!requests.data.previous} onClick={() => setPage(page - 1)}>Previous blocked items</Button>
          <Button size="small" disabled={!requests.data.next} onClick={() => setPage(page + 1)}>More blocked items</Button>
        </Stack>
      )}
    </Box>
  );
}

function GrantRow({ itemId, waitingDays, record }: { itemId: number; waitingDays: number; record: BlockingRecord }) {
  const qc = useQueryClient();
  const [reviewer, setReviewer] = useState("");
  const [reason, setReason] = useState("");
  const grant = useMutation({
    mutationFn: () => insuranceWorkApi.grantAccess(itemId, { insurance_client: record.id, client_version: record.version, reviewer: Number(reviewer), reason: reason.trim() }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["insurance"] }),
  });
  return (
    <Stack spacing={1} sx={{ borderTop: 1, borderColor: "divider", pt: 1 }}>
      <Typography variant="body2">Item #{itemId} ({waitingDays} d) needs access to {record.name === null
        ? `record #${record.id}`
        : <Link component={RouterLink} to={`/insurance/clients/${record.id}`}>{record.name}</Link>} (responsible: {record.owner_name ?? "nobody"})</Typography>
      {record.reviewers.length === 0 ? (
        <Typography variant="body2" color="text.secondary">No eligible independent verifier is available for this record. The item stays blocked.</Typography>
      ) : (
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
          <TextField select size="small" label="Verifier to give access" value={reviewer} sx={{ minWidth: 220 }} onChange={(e) => setReviewer(e.target.value)}>
            {record.reviewers.map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.full_name}</MenuItem>)}
          </TextField>
          <TextField size="small" label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} sx={{ flexGrow: 1 }} />
          <Button variant="outlined" disabled={!reviewer || !reason.trim() || grant.isPending} onClick={() => grant.mutate()} aria-label={`Give access for item ${itemId}`}>Give access</Button>
        </Stack>
      )}
      <ApiErrorAlert error={grant.error} />
    </Stack>
  );
}

function WorkDialog({ id, onClose, onDone }: { id: number; onClose: () => void; onDone: (message: string) => void }) {
  const detail = useQuery({ queryKey: ["insurance", "work", "detail", id], queryFn: () => insuranceWorkApi.detail(id), retry: false });
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md" aria-labelledby="work-title">
      <DialogTitle id="work-title">Insurance work #{id}</DialogTitle>
      <DialogContent>
        {detail.isError && <ApiErrorAlert error={detail.error} />}
        {detail.data && <WorkBody key={detail.data.version} item={detail.data} onDone={onDone} onChanged={() => void detail.refetch()} />}
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}

function Facts({ rows }: { rows: [string, string][] }) {
  return (
    <Box component="dl" sx={{ display: "grid", gridTemplateColumns: "max-content 1fr", columnGap: 2, rowGap: 0.5, m: 0 }}>
      {rows.map(([term, value]) => [
        <Typography key={`${term}-t`} component="dt" variant="body2" color="text.secondary">{term}</Typography>,
        <Typography key={`${term}-d`} component="dd" variant="body2" sx={{ m: 0 }}>{value}</Typography>,
      ])}
    </Box>
  );
}

const describe = (c: Candidate) => `${c.name} · ${c.mobile}${c.email ? ` · ${c.email}` : ""} · added ${formatDate(c.created_at.slice(0, 10))} (suggested: ${c.matched_on.join(", ")})`;

function WorkBody({ item, onDone, onChanged }: { item: WorkDetail; onDone: (message: string) => void; onChanged: () => void }) {
  const qc = useQueryClient();
  const [chosen, setChosen] = useState("");  // "new", or a candidate id
  const [confirmed, setConfirmed] = useState(false);
  const [evidence, setEvidence] = useState("");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const legacy = item.legacy_record;
  // a same-mobile or already-verified suggestion needs a reason to be set aside; a name alone does not
  const needsWhyNot = item.candidates.some((c) => c.already_verified || c.identity_changed || c.matched_on.includes("mobile"));
  const proof = { same_person_confirmed: confirmed, evidence_ref: evidence.trim(), note: note.trim() };
  const picked = item.candidates.find((c) => String(c.id) === chosen);
  const run = useMutation({
    mutationFn: async (action: "start" | "create" | "verify" | "apply" | "apply-legacy" | "confirm" | "reject" | "return") => {
      if (action === "start") await insuranceWorkApi.start(item.id, item.version);
      else if (action === "create") await insuranceWorkApi.createRecord(item.id, item.version, note.trim());
      else if (action === "verify") await insuranceWorkApi.verifyRecord(item.id, item.version, Number(chosen), proof);
      else if (action === "apply") await insuranceWorkApi.applyVerified(item.id, item.version, Number(chosen));
      else if (action === "apply-legacy") await insuranceWorkApi.applyVerified(item.id, item.version, legacy!.id);
      else if (action === "confirm") await insuranceWorkApi.confirmLegacy(item.id, item.version, proof);
      else if (action === "reject") await insuranceWorkApi.rejectLegacy(item.id, item.version, reason.trim());
      else await insuranceWorkApi.returnItem(item.id, item.version, reason.trim());
      return action;
    },
    onSuccess: async (action) => {
      await qc.invalidateQueries({ queryKey: ["insurance"] });
      if (action === "start" || action === "reject") onChanged();
      else onDone(action === "return" ? "Returned. The system assigns another reviewer if one is eligible." : "Completed.");
    },
  });
  const proofReady = confirmed && !!evidence.trim();
  const proofFields = (
    <>
      <FormControlLabel control={<Checkbox checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />}
        label="I verified that the Insurance record and the CRM client are the same person" />
      <TextField size="small" label="Identity evidence reference" value={evidence} onChange={(e) => setEvidence(e.target.value)} />
    </>
  );
  return (
    <Stack spacing={2} sx={{ pt: 1 }}>
      <Typography>{item.kind_label} · <strong>{item.status_label}</strong> · waiting {item.waiting_days} d · {item.next_action}</Typography>
      <Facts rows={[
        ["CRM client", `${item.crm.client_code} ${item.crm.name}`],
        ["Mobile / email", `${item.crm.mobile || "—"} / ${item.crm.email || "—"}`],
        ["RM (submitter's business)", item.crm.rm_name],
        ["Product", item.product],
        ["Amount", `${formatAmount(item.crm.amount)} (${item.crm.frequency.replace("_", " ").toLowerCase()})`],
        ["Reference", item.crm.reference],
        ["Transaction date", formatDate(item.crm.transaction_date)],
        ["Description", item.crm.description || "—"],
      ]} />
      <Typography variant="caption" color="text.secondary">Submitted <DateTimeText value={item.submitted_at} /> · CRM business record #{item.crm.transaction}</Typography>
      {item.blocked_reason && <Alert severity="warning">{item.blocked_reason} Return this item.</Alert>}
      {item.can_decide && item.status !== "PROCESSING" && (
        <Box><Button variant="outlined" disabled={run.isPending} onClick={() => run.mutate("start")}>Start review</Button></Box>
      )}
      {item.can_decide && legacy && (
        <Box component="section" aria-label="Earlier link">
          <Typography variant="subtitle2">Earlier link, never identity-verified</Typography>
          <Typography variant="body2">{describe(legacy)}</Typography>
          <Stack spacing={1} sx={{ mt: 1 }}>
            {legacy.identity_changed && <Alert severity="warning">The earlier verification no longer applies (the name or mobile changed since it was verified, or that business was reversed): verify the identity again.</Alert>}
            {legacy.already_verified ? (
              <Box><Button variant="contained" disabled={run.isPending} onClick={() => run.mutate("apply-legacy")}>Apply the verified relationship</Button></Box>
            ) : (<>
              {proofFields}
              <Box><Button variant="contained" disabled={!proofReady || run.isPending} onClick={() => run.mutate("confirm")}>Verify this link</Button></Box>
            </>)}
          </Stack>
        </Box>
      )}
      {item.can_decide && !legacy && (
        <Box component="section" aria-label="Decide">
          <Typography variant="subtitle2">Which Insurance record is this person?</Typography>
          {item.candidates.length === 0 && <Typography variant="body2" color="text.secondary">No possible existing record was found.</Typography>}
          <RadioGroup value={chosen} onChange={(e) => { setChosen(e.target.value); setConfirmed(false); run.reset(); }}>
            {item.candidates.map((c) => <FormControlLabel key={c.id} value={String(c.id)} control={<Radio />} label={describe(c)} />)}
            <FormControlLabel value="new" control={<Radio />} label="None of these, or identity cannot be proven: create a new record from the CRM details" />
          </RadioGroup>
          <Stack spacing={1} sx={{ mt: 1 }}>
            {chosen && chosen !== "new" && !picked?.already_verified && proofFields}
            {picked?.already_verified && <Typography variant="body2">Identity already verified for this CRM client: no new evidence is needed.</Typography>}
            {picked?.identity_changed && <Alert severity="warning">The earlier verification no longer applies (the name or mobile changed since it was verified, or that business was reversed): verify the identity again.</Alert>}
            {chosen && !picked?.already_verified && <TextField size="small" multiline minRows={2} value={note} onChange={(e) => setNote(e.target.value)}
              label={chosen === "new" && needsWhyNot ? "Why none of the suggestions (required)" : "Note (optional)"} />}
            <Box>
              {chosen === "new" && <Button variant="contained" disabled={run.isPending || (needsWhyNot && !note.trim())} onClick={() => run.mutate("create")}>Create new record</Button>}
              {picked?.already_verified && <Button variant="contained" disabled={run.isPending} onClick={() => run.mutate("apply")}>Apply the verified relationship</Button>}
              {picked && !picked.already_verified && <Button variant="contained" disabled={!proofReady || run.isPending} onClick={() => run.mutate("verify")}>Verify and link existing record</Button>}
            </Box>
          </Stack>
        </Box>
      )}
      {(item.can_decide || item.blocked_reason) && (
        <Stack spacing={1}>
          <TextField size="small" multiline minRows={2} label={legacy ? "Reason to reject the link, or to return the item" : "Reason to return the item"} value={reason} onChange={(e) => setReason(e.target.value)} />
          <Stack direction="row" spacing={1}>
            {legacy && item.can_decide && <Button color="warning" variant="outlined" disabled={!reason.trim() || run.isPending} onClick={() => run.mutate("reject")}>Reject earlier link</Button>}
            <Button color="warning" disabled={!reason.trim() || run.isPending} onClick={() => run.mutate("return")}>Return item</Button>
          </Stack>
        </Stack>
      )}
      <ApiErrorAlert error={run.error} />
      {item.links.length > 0 && <CrmLinkList links={item.links} onRevoked={() => onDone("Link revoked. A replacement needs a new verification.")} />}
      <Box component="section" aria-label="Work history">
        <Typography variant="subtitle2">History</Typography>
        {item.history.map((h, i) => (
          <Typography key={`${h.created_at}-${i}`} variant="caption" display="block">
            <DateTimeText value={h.created_at} /> · {h.event_type.replaceAll("_", " ").toLowerCase()} · {h.actor_name ?? "System"}{h.reason && ` · ${h.reason}`}
          </Typography>
        ))}
      </Box>
    </Stack>
  );
}
