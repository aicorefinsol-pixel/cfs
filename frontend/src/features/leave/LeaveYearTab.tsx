/** Leave year tab: the leave-year configuration versions, their drafts and lifecycle actions. */
import { Alert, Box, Button, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { useState } from "react";

import { PERM } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { useLeaveYears, type LeaveYear } from "./api";
import { LeaveYearDialog } from "./LeaveYearDialog";
import { HistoryDialog, LifecycleNote, ResolvePreview, StatusChip } from "./LifecycleDialogs";
import { dayMonth, NOT_CONFIGURED, yearEndRule } from "./labels";
import { VersionActions } from "./VersionActions";

export function LeaveYearTab() {
  const { hasPerm } = useAuth();
  const years = useLeaveYears();
  const canEdit = hasPerm(PERM.configureLeaveYear);
  const canActivate = hasPerm(PERM.activateLeaveYear);
  const [editing, setEditing] = useState<{ year: LeaveYear | null } | null>(null);
  const [historyId, setHistoryId] = useState<number | null>(null);
  const rows = [...(years.data ?? [])].sort((a, b) => b.version - a.version);
  return (
    <Stack spacing={2} component="section" aria-label="Leave year configuration">
      <Alert severity="info">Changing the leave year never resets or rewrites any balance.</Alert>
      <Alert severity="info">A leave-year configuration can only end at the normal end of its own leave year (for example 31 March for an April to March year). A mid-year change needs a separate approved process.</Alert>
      <ApiErrorAlert error={years.error} />
      <Stack direction="row" justifyContent="space-between" alignItems="center">
        <Typography variant="h3" component="h2">Leave year versions</Typography>
        {canEdit && <Button variant="contained" size="small" onClick={() => setEditing({ year: null })}>New draft</Button>}
      </Stack>
      {!years.isLoading && rows.length === 0 && <Alert severity="warning">{NOT_CONFIGURED}: no leave year has been configured yet.</Alert>}
      {rows.length > 0 && (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small" aria-label="Leave year versions">
            <TableHead>
              <TableRow>
                <TableCell>Version</TableCell><TableCell>Status</TableCell><TableCell>Year starts</TableCell><TableCell>Year ends</TableCell>
                <TableCell>Effective from</TableCell><TableCell>Effective to</TableCell><TableCell>Activated / retired</TableCell><TableCell>Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((y) => {
                const missing = Object.values(y.missing_for_activation ?? {});
                const problems = Object.values(y.current_problems ?? {});
                return (
                  <TableRow key={y.id}>
                    <TableCell>{y.version}</TableCell>
                    <TableCell><StatusChip status={y.status} /></TableCell>
                    <TableCell>{dayMonth(y.year_start_month, y.year_start_day)}</TableCell>
                    <TableCell>{dayMonth(y.year_end_month, y.year_end_day)}</TableCell>
                    <TableCell>{y.effective_from ?? NOT_CONFIGURED}</TableCell>
                    <TableCell>{y.effective_to ?? "No end date"}</TableCell>
                    <TableCell><LifecycleNote v={y} /></TableCell>
                    <TableCell>
                      <VersionActions kind="years" id={y.id} version={y.version} status={y.status} effectiveTo={y.effective_to} endHint={yearEndRule(y.year_start_month, y.year_start_day)} canEdit={canEdit}
                        canActivate={canActivate} onEdit={() => setEditing({ year: y })} onHistory={() => setHistoryId(y.id)} />
                      {missing.length > 0 && (
                        <Typography variant="caption" color="warning.main" component="div">
                          Still to configure: {missing.join("; ")}
                        </Typography>
                      )}
                      {problems.length > 0 && (
                        <Typography variant="caption" color="error" component="div">Problems: {problems.join("; ")}</Typography>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Box>
      )}
      <ResolvePreview<LeaveYear> kind="years" />
      {editing && <LeaveYearDialog year={editing.year} onClose={() => setEditing(null)} />}
      <HistoryDialog kind="years" id={historyId} title={`Leave year version ${rows.find((y) => y.id === historyId)?.version ?? ""} history`} onClose={() => setHistoryId(null)} />
    </Stack>
  );
}
