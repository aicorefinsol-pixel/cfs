/** Policies tab: one section per leave type with its version history, row actions and a
 * "which version applies on a date" preview. */
import { Alert, Box, Button, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { useState } from "react";

import { PERM } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useLeaveTypes, usePolicies, type LeavePolicy, type LeaveType } from "./api";
import { HistoryDialog, LifecycleNote, ResolvePreview, StatusChip } from "./LifecycleDialogs";
import { NOT_CONFIGURED } from "./labels";
import { PolicyDraftDialog } from "./PolicyDraftDialog";
import { VersionActions } from "./VersionActions";

function TypeSection({ type, versions, canEdit, canActivate }: {
  type: LeaveType; versions: LeavePolicy[]; canEdit: boolean; canActivate: boolean;
}) {
  const [editing, setEditing] = useState<{ policy: LeavePolicy | null } | null>(null);
  const [historyId, setHistoryId] = useState<number | null>(null);
  const historyVersion = versions.find((v) => v.id === historyId)?.version;
  return (
    <Box component="section" aria-label={`${type.code} policy`} sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
      <Stack spacing={2}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" useFlexGap sx={{ flexWrap: "wrap", gap: 1 }}>
          <Typography variant="h3" component="h2">{type.code} - {type.name}</Typography>
          {canEdit && <Button variant="contained" size="small" onClick={() => setEditing({ policy: null })}>New draft</Button>}
        </Stack>
        {versions.length === 0 ? (
          <Alert severity="warning">{NOT_CONFIGURED}: no policy version exists for {type.code} yet.</Alert>
        ) : (
          <Box sx={{ overflowX: "auto" }}>
            <Table size="small" aria-label={`${type.code} policy versions`}>
              <TableHead>
                <TableRow>
                  <TableCell>Version</TableCell><TableCell>Status</TableCell><TableCell>Effective from</TableCell>
                  <TableCell>Effective to</TableCell><TableCell>Activated / retired</TableCell><TableCell>Actions</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {versions.map((v) => (
                  <TableRow key={v.id}>
                    <TableCell>{v.version}</TableCell>
                    <TableCell><StatusChip status={v.status} /></TableCell>
                    <TableCell>{v.effective_from ?? NOT_CONFIGURED}</TableCell>
                    <TableCell>{v.effective_to ?? "No end date"}</TableCell>
                    <TableCell><LifecycleNote v={v} /></TableCell>
                    <TableCell>
                      <VersionActions kind="policies" id={v.id} version={v.version} status={v.status} effectiveTo={v.effective_to} canEdit={canEdit}
                        canActivate={canActivate} activationBlocked={v.you_prepared_or_edited === true} onEdit={() => setEditing({ policy: v })} onHistory={() => setHistoryId(v.id)} />
                      {v.status === "DRAFT" && Object.keys(v.missing_for_activation ?? {}).length > 0 && (
                        <Typography variant="caption" color="warning.main" component="div">
                          Still to configure: {Object.keys(v.missing_for_activation ?? {}).length} value(s)
                        </Typography>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Box>
        )}
        <ResolvePreview<LeavePolicy> kind="policies" leaveType={type.code} />
      </Stack>
      {editing && <PolicyDraftDialog leaveType={type} policy={editing.policy} onClose={() => setEditing(null)} />}
      <HistoryDialog kind="policies" id={historyId} title={`${type.code} policy version ${historyVersion ?? ""} history`} onClose={() => setHistoryId(null)} />
    </Box>
  );
}

export function PoliciesTab() {
  const { hasPerm } = useAuth();
  const types = useLeaveTypes();
  const policies = usePolicies();
  const canEdit = hasPerm(PERM.configureLeavePolicy);
  const canActivate = hasPerm(PERM.activateLeavePolicy);
  return (
    <Stack spacing={2}>
      <ApiErrorAlert error={types.error ?? policies.error} />
      {[...(types.data ?? [])].sort((a, b) => a.sort_order - b.sort_order).map((type) => (
        <TypeSection key={type.id} type={type} canEdit={canEdit} canActivate={canActivate}
          versions={(policies.data ?? []).filter((p) => p.leave_type_code === type.code).sort((a, b) => b.version - a.version)} />
      ))}
    </Stack>
  );
}
