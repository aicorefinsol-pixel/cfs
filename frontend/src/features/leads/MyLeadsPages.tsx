import { Box, Button, Paper, Stack, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";

import { pipelineApi } from "../../api/endpoints";
import { PERM, type MyLead } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { CallHistory } from "./CallHistory";
import { ClosureRm } from "./ClosureRm";
import { useAuth } from "../../app/AuthProvider";
import { useMarkLeadRead, useUnreadLeads } from "../leadInbox/leadInbox";
import { UnreadMark } from "../leadInbox/UnreadBadge";
import { BackToList } from "../leadHub/BackToList";
import { returnStateFrom } from "../leadHub/returnTo";
import { CallLogForm } from "./CallLogForm";
import { FollowUpQueue } from "./FollowUpQueue";
import { LEAD_STAGE_LABEL } from "./labels";
import { useMyLead, useMyLeads } from "./queries";

/** A Relationship Manager's own open leads. No source or marketing information exists here. */
/** `embedded`: shown inside the RM Workspace, which already carries the title and the combined follow-ups. */
export function MyLeadsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const navigate = useNavigate();
  const location = useLocation();
  const [page, setPage] = useState(0);
  const leads = useMyLeads(page + 1);
  const unreadIds = new Set(useUnreadLeads().dm_ids);
  const columns: Column<MyLead>[] = [
    { key: "ref", header: "Lead", render: (l) => <>{unreadIds.has(l.id) && <UnreadMark />}<strong>{l.ref}</strong></> },
    { key: "name", header: "Name", render: (l) => l.name },
    { key: "phone", header: "Phone", render: (l) => l.phone },
    { key: "city", header: "City", render: (l) => l.city || "—" },
    { key: "stage", header: "Stage", render: (l) => LEAD_STAGE_LABEL[l.stage] },
    { key: "assigned", header: "Assigned", render: (l) => <DateTimeText value={l.assigned_at} /> },
    { key: "open", header: "", render: (l) => <Button size="small" onClick={() => navigate(`/my-leads/${l.id}`, { state: embedded ? returnStateFrom(location) : undefined })}>Open</Button> },
  ];
  return (
    <Stack spacing={2}>
      {!embedded && (
        <Box>
          <Typography variant="h2" component="h1">My leads</Typography>
          <Typography color="text.secondary">Leads assigned to you.</Typography>
        </Box>
      )}
      {!embedded && <FollowUpQueue />}
      {leads.isError && <ApiErrorAlert error={leads.error} />}
      <DataTable caption="My leads" columns={columns} rows={leads.data?.results ?? []} getRowId={(l) => l.id}
        loading={leads.isLoading} total={leads.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="No leads are assigned to you." />
    </Stack>
  );
}

export function MyLeadDetailPage() {
  const id = Number(useParams().id);
  const lead = useMyLead(id);
  useMarkLeadRead("dm", id, Boolean(lead.data));
  const { hasPerm } = useAuth();
  const navigate = useNavigate();
  const qcInterested = useQueryClient();
  const interested = useMutation({
    mutationFn: () => pipelineApi.interested(id),
    // The lead leaves the Assigned list and enters the pipeline: refresh both lists before moving on.
    onSuccess: async (r) => {
      await qcInterested.invalidateQueries({ queryKey: ["my-leads"] });
      await qcInterested.invalidateQueries({ queryKey: ["rm-pipeline"] });
      navigate(`/crm/rm-pipeline/${r.id}`);
    },
  });
  if (lead.isError) return <><ApiErrorAlert error={lead.error} /><BackToList kind="dm" /></>;
  const l = lead.data;
  if (!l) return <Typography>Loading…</Typography>;
  return (
    <Stack spacing={2}>
      <BackToList kind="dm" />
      <Typography variant="h2" component="h1">{l.ref} · {l.name}</Typography>
      <Paper sx={{ p: 2 }}>
        <Box component="dl" sx={{ display: "grid", gridTemplateColumns: "160px 1fr", rowGap: 0.5, m: 0 }}>
          {([["Phone", l.phone], ["Email", l.email || "—"], ["City", l.city || "—"], ["Product interest", l.product_interest || "—"]] as const).map(([k, v]) => (
            <Box key={k} sx={{ display: "contents" }}><dt>{k}</dt><dd style={{ margin: 0 }}>{v}</dd></Box>
          ))}
        </Box>
      </Paper>
      {/* Round 3: the same permission the convert API checks (leads.work_own_leads). */}
      {/* Dec 2026: the RM's decision is Interested / Not Interested. Interested opens ONE pipeline
          item (the lead is not converted); converting to a client happens later from that item. */}
      {hasPerm(PERM.workOwnLeads) && (
        <Stack spacing={1}>
          <Box><Button variant="contained" color="success" disabled={interested.isPending} onClick={() => interested.mutate()}>Interested</Button></Box>
          <ApiErrorAlert error={interested.error} />
        </Stack>
      )}
      <ClosureRm lead={l} />
      <CallLogForm leadId={l.id} />
      <CallHistory calls={l.call_history} nextFollowupAt={l.next_followup_at} leadId={l.id} />
    </Stack>
  );
}
