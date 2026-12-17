/** P7 (27 Oct 2026, design review of kra-performance-preview.zip): the page header pattern the
 * design uses on every page - a small eyebrow line (area · date), the title, one line on what the
 * page is for, and the page's main action on the right. Layout only; it uses the app's theme. */
import { Box, Stack, Typography } from "@mui/material";
import type { ReactNode } from "react";

export function PageHeader({ eyebrow, title, subtitle, actions }: {
  eyebrow?: string; title: string; subtitle?: ReactNode; actions?: ReactNode;
}) {
  return (
    <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5} sx={{ justifyContent: "space-between", alignItems: { sm: "flex-end" } }}>
      <Box sx={{ minWidth: 0 }}>
        {eyebrow && (
          <Typography variant="overline" component="p" color="text.secondary" sx={{ fontWeight: 600, letterSpacing: "0.08em", lineHeight: 1.6 }}>
            {eyebrow}
          </Typography>
        )}
        <Typography variant="h2" component="h1">{title}</Typography>
        {subtitle && <Typography color="text.secondary" sx={{ maxWidth: "75ch" }}>{subtitle}</Typography>}
      </Box>
      {actions && <Stack direction="row" spacing={1} sx={{ flexShrink: 0 }}>{actions}</Stack>}
    </Stack>
  );
}
