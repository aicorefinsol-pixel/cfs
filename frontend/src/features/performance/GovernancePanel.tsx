/** N7 (27 Oct 2026): information for the reviewer of a KRA month. It never blocks finalizing
 * and changes nothing: pending decisions of the month, what a recalculation now would change
 * (months not finalized), and business transactions changed after finalization.
 * P7 (27 Oct 2026, design review): laid out as the design's "review focus" card - one titled
 * section per kind of information, each with its count. The wording and the data are unchanged. */
import { Box, Chip, Divider, Paper, Stack, Typography } from "@mui/material";
import type { ReactNode } from "react";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText, formatBusinessDate } from "../../components/DateTimeText";
import { useKraGovernance } from "./api";

const shown = (value: string | null, na: string) => (value !== null ? value : na ? `N/A (${na})` : "—");

function Section({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  return (
    <Box component="section" aria-label={title}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 0.5 }}>
        <Typography variant="subtitle2" component="h3">{title}</Typography>
        {count !== undefined && <Chip size="small" variant="outlined" label={count} aria-label={`${count} items`} />}
      </Stack>
      <Stack spacing={0.25}>{children}</Stack>
    </Box>
  );
}

export function GovernancePanel({ monthId }: { monthId: number }) {
  const q = useKraGovernance(monthId);
  if (q.isError) return <ApiErrorAlert error={q.error} />;
  const g = q.data;
  if (!g) return null;
  const changes = g.source_changes.checked ? g.source_changes.changes : [];
  const shadow = g.r12_shadow ?? null;
  if (g.pending_items.length === 0 && changes.length === 0 && g.post_finalize_changes.length === 0 && !shadow) return null;
  const sections: ReactNode[] = [];
  if (g.pending_items.length > 0) {
    sections.push(
      <Section key="pending" title="Waiting for a decision" count={g.pending_items.reduce((n, p) => n + p.count, 0)}>
        {g.pending_items.map((p) => (
          <Typography key={p.kind} variant="body2">{p.message} ({p.count})</Typography>
        ))}
      </Section>);
  }
  if (changes.length > 0) {
    sections.push(
      <Section key="changes" title="Would change on recalculation" count={changes.length}>
        <Typography variant="body2">
          A recalculation now would change these figures
          {g.source_changes.calculated_at && <> (last calculated <DateTimeText value={g.source_changes.calculated_at} />)</>}:
        </Typography>
        {changes.map((c) => (
          <Typography key={c.component_id} variant="body2">
            {c.component}: {shown(c.stored_actual, c.stored_na_reason)} → {shown(c.current_actual, c.current_na_reason)}
          </Typography>
        ))}
      </Section>);
  }
  if (shadow) {
    sections.push(
      <Section key="r12" title="R12 IAP counting (shadow comparison)">
        <Typography variant="body2">
          {shadow.component}: {shadow.count} counted ({shadow.mode.replaceAll("_", " ").toLowerCase()}); if only HR-verified sessions counted it would be {shadow.verified_only_count}
          {shadow.difference !== 0 ? ` (${shadow.difference > 0 ? "+" : ""}${shadow.difference})` : " (no change)"}. Shadow comparison only.
          {/* P6 (owner decision, 27 Oct 2026): no automatic switch. */}
          {shadow.review_due_on ? ` Review due ${formatBusinessDate(shadow.review_due_on)}.` : ""} A mode switch needs Admin/Boss approval and a documented impact review; finalized months are never recalculated.
        </Typography>
      </Section>);
  }
  if (g.post_finalize_changes.length > 0) {
    sections.push(
      <Section key="after" title="Changed after finalization" count={g.post_finalize_changes.length}>
        <Typography variant="body2">Business transactions changed after this month was finalized (the month is not changed):</Typography>
        {g.post_finalize_changes.map((r) => (
          <Typography key={`${r.kind}-${r.transaction_id}`} variant="body2">
            {r.external_ref || `#${r.transaction_id}`} ({r.transaction_date}):{" "}
            {r.kind === "COUNTED_NO_LONGER_VERIFIED" ? `counted, now ${r.status.toLowerCase()}` : "verified after finalization, not counted"}
          </Typography>
        ))}
      </Section>);
  }
  return (
    <Paper component="section" aria-label="Reviewer information"
      sx={{ p: { xs: 2, sm: 2.5 }, borderLeftWidth: 4, borderLeftColor: "info.main" }}>
      <Typography variant="h3" component="h2">Review focus</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>Reviewer information (does not block finalizing)</Typography>
      <Stack spacing={1.5} divider={<Divider flexItem />}>{sections}</Stack>
    </Paper>
  );
}
