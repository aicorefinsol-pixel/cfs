/** P7 (27 Oct 2026, design review): the row of summary figures at the top of a page. Each figure
 * is counted from data the page already loads - never a target, a score or a made-up value.
 * A tile marked "attention" is highlighted only while its count is above zero. */
import { Box, Paper, Typography } from "@mui/material";

export interface SummaryTile { label: string; value: number | null | undefined; hint?: string; attention?: boolean; }

export function SummaryTiles({ label, tiles }: { label: string; tiles: SummaryTile[] }) {
  return (
    <Box component="section" aria-label={label}
      sx={{ display: "grid", gap: 1.5, gridTemplateColumns: { xs: "repeat(2, minmax(0, 1fr))", md: `repeat(${tiles.length}, minmax(0, 1fr))` } }}>
      {tiles.map((t) => {
        const flagged = !!t.attention && (t.value ?? 0) > 0;
        return (
          <Paper key={t.label} role="group" aria-label={`${t.label}: ${t.value ?? "loading"}`}
            sx={{ p: 2, borderLeftWidth: flagged ? 4 : 1, borderLeftColor: flagged ? "warning.main" : "divider" }}>
            <Typography variant="body2" color="text.secondary">{t.label}</Typography>
            <Typography variant="h3" component="p" sx={{ fontVariantNumeric: "tabular-nums" }}>{t.value ?? "—"}</Typography>
            {t.hint && <Typography variant="caption" color="text.secondary">{t.hint}</Typography>}
          </Paper>
        );
      })}
    </Box>
  );
}
