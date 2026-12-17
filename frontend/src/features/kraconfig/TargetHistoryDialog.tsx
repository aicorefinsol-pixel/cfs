/** 29 Oct 2026: one KPI's target across every version of its plan family (status, effective
 * dates, value, basis, placeholder) and the audited target changes, with the approval reference
 * recorded when a placeholder was cleared. Read-only; the backend assembles it. */
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableHead,
  TableRow, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";

import type { KpiCfgTargetHistoryEvent } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { cfgApi, cfgKeys } from "./api";
import { period, plain } from "./labels";

const BASIS: Record<string, string> = { PER_MONTH: "per month", PER_WORKING_DAY: "per working day" };
const ACTION: Record<string, string> = {
  line_created: "Line added",
  line_updated: "Target changed",
  line_placeholder_cleared: "Placeholder approved",
};

function describe(values: Record<string, unknown> | null): string {
  if (!values) return "—";
  const parts: string[] = [];
  if ("target_value" in values) parts.push(`target ${values.target_value == null ? "none" : plain(String(values.target_value))}`);
  if ("target_basis" in values) parts.push(BASIS[String(values.target_basis)] ?? String(values.target_basis));
  if ("target_is_placeholder" in values) parts.push(values.target_is_placeholder ? "placeholder" : "approved");
  if ("weight" in values) parts.push(`${plain(String(values.weight))} points`);
  if ("target_note" in values && values.target_note) parts.push(`note: ${String(values.target_note)}`);
  return parts.join(" · ") || "—";
}

export function TargetHistoryDialog({ open, configuration, kpi, onClose }: {
  open: boolean; configuration: string; kpi: { id: number; code: string; name: string } | null; onClose: () => void;
}) {
  const { data, error, isLoading } = useQuery({
    queryKey: [...cfgKeys.all, "target-history", configuration, kpi?.id],
    queryFn: () => cfgApi.targetHistory(configuration, (kpi as { id: number }).id),
    enabled: open && !!kpi,
  });
  const events: KpiCfgTargetHistoryEvent[] = data?.events ?? [];
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="md" aria-labelledby="target-history-title">
      <DialogTitle id="target-history-title">{kpi ? `Target history: ${kpi.code} in ${configuration}` : "Target history"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <ApiErrorAlert error={error} />
          {isLoading && <Typography color="text.secondary">Loading…</Typography>}
          {data && (
            <>
              <Typography variant="body2" color="text.secondary">
                {kpi?.name} · unit {data.unit || "—"} · {data.direction === "LOWER" ? "lower is better" : "higher is better"}.
                An active plan is never edited: a new version with a future effective date replaces it.
              </Typography>
              <Table size="small" aria-label="Target by plan version">
                <TableHead><TableRow>
                  <TableCell>Version</TableCell><TableCell>Status</TableCell><TableCell>Effective</TableCell>
                  <TableCell>Target</TableCell><TableCell>Points</TableCell><TableCell>Note</TableCell>
                </TableRow></TableHead>
                <TableBody>
                  {data.versions.map((v) => (
                    <TableRow key={v.version}>
                      <TableCell>v{v.version}</TableCell>
                      <TableCell>{v.status}</TableCell>
                      <TableCell>{period(v.effective_from, v.effective_to)}</TableCell>
                      <TableCell>
                        {!v.in_plan ? "Not in this version" : v.target_value == null ? "—" : `${plain(v.target_value)} ${BASIS[v.target_basis] ?? ""}`}
                        {v.target_is_placeholder && <Chip size="small" color="warning" sx={{ ml: 1 }} label="Placeholder" />}
                      </TableCell>
                      <TableCell>{v.weight == null ? "—" : plain(v.weight)}</TableCell>
                      <TableCell>{v.target_note || "—"}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Typography variant="subtitle2" component="h3">Audited changes</Typography>
              {events.length === 0 ? (
                <Typography variant="body2" color="text.secondary">No recorded target changes.</Typography>
              ) : (
                <Table size="small" aria-label="Audited target changes">
                  <TableHead><TableRow>
                    <TableCell>When</TableCell><TableCell>Version</TableCell><TableCell>Change</TableCell>
                    <TableCell>Before</TableCell><TableCell>After</TableCell><TableCell>By (user id)</TableCell>
                  </TableRow></TableHead>
                  <TableBody>
                    {events.map((e, i) => (
                      <TableRow key={`${e.at}-${i}`}>
                        <TableCell><DateTimeText value={e.at} /></TableCell>
                        <TableCell>{e.version == null ? "—" : `v${e.version}`}</TableCell>
                        <TableCell>
                          {ACTION[e.action] ?? e.action}
                          {e.approval_reference && <Typography variant="caption" component="div">Approval: {e.approval_reference}</Typography>}
                        </TableCell>
                        <TableCell>{describe(e.old)}</TableCell>
                        <TableCell>{describe(e.new)}</TableCell>
                        <TableCell>{e.actor ?? "system"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              <Alert severity="info" icon={false}>
                Employee targets for this KPI: {data.overrides.APPROVED ?? 0} approved, {data.overrides.PROPOSED ?? 0} awaiting approval,{" "}
                {data.overrides.REJECTED ?? 0} rejected (see Plan selection).
              </Alert>
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}
