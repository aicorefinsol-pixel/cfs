/** For whoever manages the verification rules: waiting Insurance verification work, with no
 * client information. Nobody chooses a reviewer; "Reassign" asks the system for another one.
 * Hidden when the server refuses or nothing is waiting. */
import { Alert, Box, Button, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { insuranceWorkApi, type OversightRow } from "./workApi";

const ATTENTION: Record<string, string> = { NO_REVIEWER: "No eligible reviewer", ACCESS_REQUIRED: "Reviewer needs record access", OVERDUE: "Overdue" };

export function InsuranceWorkOversight() {
  const qc = useQueryClient();
  const [page, setPage] = useState(0);
  const key = ["insurance-work-oversight", page];
  const list = useQuery({ queryKey: key, queryFn: () => insuranceWorkApi.oversight(page + 1), retry: false });
  const refresh = () => qc.invalidateQueries({ queryKey: ["insurance-work-oversight"] });
  const sweep = useMutation({ mutationFn: insuranceWorkApi.runOversight, onSuccess: refresh });
  const reassign = useMutation({ mutationFn: (id: number) => insuranceWorkApi.reassign(id), onSuccess: refresh });
  if (!list.data?.count) return null;
  const rows = list.data.results;
  const columns: Column<OversightRow>[] = [
    { key: "id", header: "Item", render: (r) => `#${r.id}` },
    { key: "kind", header: "Work", render: (r) => r.kind_label },
    { key: "product", header: "Product", render: (r) => r.product },
    { key: "age", header: "Waiting", render: (r) => `${r.waiting_days} d` },
    { key: "status", header: "Status", render: (r) => r.status_label },
    { key: "who", header: "Reviewer", render: (r) => r.assignee_name ?? "Unassigned" },
    { key: "attention", header: "Attention", render: (r) => r.access_resolution === "NOBODY_CAN_RESOLVE" ? "Blocked: no authorized person can give access" : ATTENTION[r.attention] ?? "—" },
    { key: "act", header: "", render: (r) => <Button size="small" disabled={reassign.isPending} onClick={() => reassign.mutate(r.id)} aria-label={`Reassign item ${r.id}`}>Reassign</Button> },
  ];
  return (
    <Box component="section" aria-label="Insurance work needing management">
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>Insurance work</Typography>
      {rows.some((r) => r.attention === "NO_REVIEWER") && (
        <Alert severity="error">Some Insurance items have no eligible independent verifier. They stay pending; no identity is approved automatically.</Alert>
      )}
      {rows.some((r) => r.attention === "ACCESS_REQUIRED") && (
        <Alert severity="warning">Some items need a verifier with access to an existing record. An Insurance Manager who can open it sees the details on Insurance Work.</Alert>
      )}
      <Button size="small" variant="outlined" sx={{ my: 1 }} disabled={sweep.isPending} onClick={() => sweep.mutate()}>Assign waiting work now</Button>
      {sweep.data && (sweep.data.deferred > 0 || sweep.data.uncreated > 0) && (
        <Alert severity="info">{sweep.data.deferred} item(s) and {sweep.data.uncreated} not yet created are left for the next runs.</Alert>
      )}
      <ApiErrorAlert error={sweep.error ?? reassign.error} />
      <DataTable caption="Waiting Insurance work" columns={columns} rows={rows} getRowId={(r) => r.id}
        loading={list.isFetching} total={list.data.count} page={page} onPageChange={setPage} emptyMessage="Nothing is waiting." />
    </Box>
  );
}
