/** Presentation pieces of the Employee Activity screens. They use the app's own theme and tokens
 * (navy ink, soft-grey paper, 6 px corners) with one soft blue accent; nothing here fetches data. */
import {
  Avatar, Box, Button, LinearProgress, Paper, Skeleton, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TablePagination, TableRow,
  Tooltip, Typography, useMediaQuery,
} from "@mui/material";
import { alpha, type SxProps, type Theme, useTheme } from "@mui/material/styles";
import { CircleAlert, Inbox, RotateCw, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { ApiError } from "../../../api/apiClient";
import { tokens } from "../../../app/theme";
import { initials, percent } from "./progress";

export const accent = { main: "#2F5F9E", soft: "#EDF3FB", line: "#C8D8EC" };
export type Tone = "neutral" | "info" | "success" | "warning" | "error";
/** Text on tint pairs, all at least 4.5:1. */
export const TONE: Record<Tone, { fg: string; bg: string }> = {
  neutral: { fg: tokens.muted, bg: "#EEF0F4" },
  info: { fg: "#28548C", bg: accent.soft },
  success: { fg: "#1E6B3C", bg: "#E8F5EC" },
  warning: { fg: "#8A5200", bg: "#FDF3E1" },
  error: { fg: "#B3261E", bg: "#FCECEB" },
};

export const card: SxProps<Theme> = { boxShadow: "0 1px 2px rgba(23, 39, 66, 0.05)" };
export const focusRing = { "&:focus-visible": { outline: `2px solid ${accent.main}`, outlineOffset: 2 } };
const quick = { transition: "background-color 140ms ease, color 140ms ease, opacity 140ms ease", "@media (prefers-reduced-motion: reduce)": { transition: "none" } };
const numeric = { fontVariantNumeric: "tabular-nums" };

export function Pill({ tone = "neutral", icon: Icon, children }: { tone?: Tone; icon?: LucideIcon; children: ReactNode }) {
  return (
    <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.5, px: 1, py: 0.25, borderRadius: 10, whiteSpace: "nowrap",
      color: TONE[tone].fg, bgcolor: TONE[tone].bg, fontSize: "0.75rem", fontWeight: 600, lineHeight: 1.5 }}>
      {Icon && <Icon size={13} aria-hidden />}{children}
    </Box>
  );
}

export function PersonAvatar({ name, size = 34 }: { name: string; size?: number }) {
  return <Avatar aria-hidden sx={{ width: size, height: size, fontSize: size * 0.38, fontWeight: 600, bgcolor: accent.soft, color: accent.main, border: `1px solid ${accent.line}` }}>{initials(name)}</Avatar>;
}

/** Green when met, amber when the dates are over and it was missed, blue while the day is running. */
export const progressTone = (pct: number, over: boolean): Tone => (pct >= 100 ? "success" : over ? "warning" : "info");

function Bar({ pct, tone, label, height = 4 }: { pct: number; tone: Tone; label: string; height?: number }) {
  return (
    <LinearProgress variant="determinate" value={Math.min(100, pct)} aria-label={label}
      sx={{ height, borderRadius: height, bgcolor: "#E6EAF1", "& .MuiLinearProgress-bar": { borderRadius: height, bgcolor: tone === "info" ? accent.main : TONE[tone].fg } }} />
  );
}

/** "14 / 20" over a thin bar in a table cell; "14 / —" with the reason when there is no target. */
export function TargetCell({ actual, target, label, over, note, sub }: { actual: number; target: number | null; label: string; over: boolean; note?: string; sub?: string }) {
  const pct = percent(actual, target);
  const figures = (
    <Box component="span" sx={{ ...numeric, whiteSpace: "nowrap" }}>
      <Box component="strong" sx={{ fontWeight: 600 }}>{actual}</Box><Box component="span" sx={{ color: "text.secondary" }}> / {target ?? "—"}</Box>
    </Box>
  );
  return (
    <Box sx={{ minWidth: 92 }}>
      <Stack direction="row" sx={{ justifyContent: "space-between", gap: 1, mb: pct === null ? 0 : 0.5 }}>
        {note && target === null ? <Tooltip title={note} arrow><span tabIndex={0}>{figures}</span></Tooltip> : figures}
        {pct !== null && <Typography component="span" variant="caption" sx={{ ...numeric, fontWeight: 600, color: TONE[progressTone(pct, over)].fg }}>{pct}%</Typography>}
      </Stack>
      {pct !== null && <Bar pct={pct} tone={progressTone(pct, over)} label={`${label} progress`} />}
      {sub && <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.25, whiteSpace: "nowrap" }}>{sub}</Typography>}
    </Box>
  );
}

/** Recorded completions and inferred ones are never added together. */
export function FollowUpCounts({ due, completed, inferred }: { due: number; completed: number; inferred: number }) {
  if (!due) return <Box component="span" sx={{ color: "text.secondary" }}>None due</Box>;
  return (
    <Box sx={numeric}>
      <Box component="span" sx={{ whiteSpace: "nowrap" }}>{due} due · {completed} completed</Box>
      {inferred > 0 && <Typography variant="caption" color="text.secondary" component="div" sx={{ whiteSpace: "nowrap" }}>{inferred} contacted later (inferred)</Typography>}
    </Box>
  );
}

export interface Kpi { label: string; value: number; icon: LucideIcon; target?: number | null; hint?: ReactNode; tone?: Tone; over?: boolean; now?: boolean; }

/** Marks a figure that is today's position and does not follow the chosen dates. */
export const NowTag = () => <Tooltip title="The position now, whatever dates are chosen" arrow><span><Pill>Now</Pill></span></Tooltip>;

/** One compact figure. `target` given (even null) makes it a target card. */
export function KpiCard({ label, value, icon: Icon, target, hint, tone = "info", over = false, now = false }: Kpi) {
  const pct = target === undefined ? null : percent(value, target);
  const shown = target === undefined ? `${value}` : `${value} / ${target ?? "—"}`;
  return (
    <Paper role="group" aria-label={`${label}: ${shown}`} sx={{ ...card, p: 2, minWidth: 0, display: "flex", flexDirection: "column" }}>
      <Stack direction="row" sx={{ alignItems: "center", gap: 1, minHeight: 36 }}>
        <Box aria-hidden sx={{ width: 28, height: 28, borderRadius: 1, display: { xs: now ? "none" : "grid", sm: "grid" }, placeItems: "center", flexShrink: 0, color: TONE[tone].fg, bgcolor: TONE[tone].bg }}><Icon size={16} /></Box>
        <Typography variant="body2" sx={{ color: "text.secondary", fontWeight: 500, lineHeight: 1.3 }}>{label}</Typography>
        {now && <Box sx={{ ml: "auto" }}><NowTag /></Box>}
      </Stack>
      <Stack direction="row" sx={{ alignItems: "baseline", gap: 0.75, mt: 1.25 }}>
        <Typography component="span" sx={{ ...numeric, fontSize: "1.625rem", fontWeight: 600, lineHeight: 1.15, color: tone === "error" ? TONE.error.fg : "text.primary" }}>{value}</Typography>
        {target !== undefined && <Typography component="span" variant="body2" color="text.secondary" sx={numeric}>/ {target ?? "—"}</Typography>}
        {pct !== null && <Typography component="span" variant="body2" sx={{ ...numeric, ml: "auto", fontWeight: 600, color: TONE[progressTone(pct, over)].fg }}>{pct}%</Typography>}
      </Stack>
      {pct !== null && <Box sx={{ mt: 1 }}><Bar pct={pct} tone={progressTone(pct, over)} label={`${label} progress`} height={5} /></Box>}
      {hint && <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 1 }}>{hint}</Typography>}
    </Paper>
  );
}

/** Two across on phones, three on tablets, one row on desktop. */
export function KpiGrid({ label, items }: { label: string; items: Kpi[] }) {
  return (
    <Box component="section" aria-label={label} sx={{ display: "grid", gap: 1.5, gridTemplateColumns: {
      xs: "repeat(2, minmax(0, 1fr))", sm: `repeat(${Math.min(3, items.length)}, minmax(0, 1fr))`, lg: `repeat(${items.length}, minmax(0, 1fr))` } }}>
      {items.map((k) => <KpiCard key={k.label} {...k} />)}
    </Box>
  );
}

export function KpiSkeleton({ count }: { count: number }) {
  return (
    <Box aria-busy="true" aria-label="Loading figures" sx={{ display: "grid", gap: 1.5, gridTemplateColumns: { xs: "repeat(2, minmax(0, 1fr))", sm: "repeat(3, minmax(0, 1fr))", lg: `repeat(${count}, minmax(0, 1fr))` } }}>
      {Array.from({ length: count }, (_, i) => <Skeleton key={i} variant="rounded" height={112} />)}
    </Box>
  );
}

function Notice({ icon: Icon, tone, title, children }: { icon: LucideIcon; tone: Tone; title: string; children?: ReactNode }) {
  return (
    <Stack sx={{ alignItems: "center", textAlign: "center", gap: 0.75, px: 2, py: 5 }}>
      <Box aria-hidden sx={{ width: 44, height: 44, borderRadius: "50%", display: "grid", placeItems: "center", color: TONE[tone].fg, bgcolor: TONE[tone].bg, mb: 0.5 }}><Icon size={20} /></Box>
      <Typography sx={{ fontWeight: 600 }}>{title}</Typography>
      {children}
    </Stack>
  );
}

/** The API's own message, and Retry unless the answer is a refusal or "not found". */
export function ErrorState({ error, onRetry, what, action }: { error: unknown; onRetry: () => void; what: string; action?: ReactNode }) {
  const known = error instanceof ApiError;
  const canRetry = !known || (error.status !== 403 && error.status !== 404);
  return (
    <Paper role="alert" sx={card}>
      <Notice icon={CircleAlert} tone="error" title={`We could not load ${what}`}>
        <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 420 }}>{known ? error.message : "Check your connection and try again."}</Typography>
        <Stack direction="row" spacing={1} sx={{ mt: 1.5 }}>
          {canRetry && <Button size="small" variant="outlined" startIcon={<RotateCw size={15} />} onClick={onRetry}>Retry</Button>}
          {action}
        </Stack>
      </Notice>
    </Paper>
  );
}

export interface ActivityColumn<T> { key: string; header: string; render: (row: T) => ReactNode; align?: "left" | "right"; width?: number | string; }
interface TableProps<T> {
  caption: string; columns: ActivityColumn<T>[]; rows: T[]; getRowId: (row: T) => string | number; loading: boolean; updating?: boolean;
  emptyTitle: string; emptyHint?: string; emptyIcon?: LucideIcon; total?: number; page?: number; pageSize?: number; onPageChange?: (page: number) => void;
}

/** A readable table on wide screens; the same rows as labelled cards on a phone (the first column is
 * the card's title). The header stays in place while a request is running. */
export function ActivityTable<T>({ caption, columns, rows, getRowId, loading, updating = false, emptyTitle, emptyHint, emptyIcon = Inbox, total = rows.length, page = 0, pageSize = 25, onPageChange }: TableProps<T>) {
  const phone = useMediaQuery(useTheme().breakpoints.down("sm"));
  const empty = !loading && rows.length === 0;
  const footer = onPageChange && total > pageSize && (
    <TablePagination component="div" count={total} page={page} onPageChange={(_, next) => onPageChange(next)} rowsPerPage={pageSize} rowsPerPageOptions={[pageSize]} sx={{ borderTop: 1, borderColor: "divider" }} />
  );
  const emptyState = <Notice icon={emptyIcon} tone="neutral" title={emptyTitle}>{emptyHint && <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 420 }}>{emptyHint}</Typography>}</Notice>;
  if (phone) {
    const [title, ...rest] = columns;
    return (
      <Paper component="section" aria-label={caption} aria-busy={loading || updating} sx={{ ...card, overflow: "hidden" }}>
        {loading && <Stack spacing={1} sx={{ p: 2 }}>{[0, 1, 2].map((i) => <Skeleton key={i} variant="rounded" height={96} />)}</Stack>}
        {empty && emptyState}
        <Box component="ul" sx={{ listStyle: "none", m: 0, p: 0, opacity: updating ? 0.6 : 1 }}>
          {rows.map((row) => (
            <Box component="li" key={getRowId(row)} sx={{ p: 2, "& + li": { borderTop: 1, borderColor: "divider" } }}>
              <Box sx={{ mb: 1.25 }}>{title.render(row)}</Box>
              <Box component="dl" sx={{ m: 0, display: "grid", gridTemplateColumns: "minmax(96px, 38%) minmax(0, 1fr)", rowGap: 0.75, columnGap: 1.5 }}>
                {rest.filter((c) => c.header).map((c) => (
                  <Box key={c.key} sx={{ display: "contents" }}>
                    <Typography component="dt" variant="caption" color="text.secondary" sx={{ pt: 0.25 }}>{c.header}</Typography>
                    <Typography component="dd" variant="body2" sx={{ m: 0, minWidth: 0 }}>{c.render(row)}</Typography>
                  </Box>
                ))}
              </Box>
            </Box>
          ))}
        </Box>
        {footer}
      </Paper>
    );
  }
  return (
    <Paper sx={{ ...card, overflow: "hidden" }}>
      <TableContainer tabIndex={0} role="region" aria-label={`${caption} table`} sx={focusRing}>
        <Table size="small" aria-label={caption} aria-busy={loading || updating}>
          <TableHead>
            <TableRow sx={{ bgcolor: "#F8F9FB" }}>
              {columns.map((c) => <TableCell key={c.key} align={c.align} sx={{ width: c.width, py: 1.25, whiteSpace: "nowrap", fontSize: "0.75rem", letterSpacing: "0.01em" }}>{c.header}</TableCell>)}
            </TableRow>
          </TableHead>
          <TableBody sx={{ opacity: updating ? 0.6 : 1, ...quick }}>
            {loading && Array.from({ length: 5 }, (_, i) => (
              <TableRow key={i} aria-hidden>{columns.map((c) => <TableCell key={c.key} sx={{ py: 1.5 }}><Skeleton height={18} width={c.align === "right" ? "50%" : "80%"} sx={{ ml: c.align === "right" ? "auto" : 0 }} /></TableCell>)}</TableRow>
            ))}
            {!loading && rows.map((row) => (
              <TableRow key={getRowId(row)} sx={{ ...quick, "&:hover": { bgcolor: alpha(accent.soft, 0.6) }, "&:last-child td": { borderBottom: 0 } }}>
                {columns.map((c) => <TableCell key={c.key} align={c.align} sx={{ py: 1.25, verticalAlign: "top", ...(c.align === "right" ? numeric : {}) }}>{c.render(row)}</TableCell>)}
              </TableRow>
            ))}
            {empty && <TableRow><TableCell colSpan={columns.length} sx={{ borderBottom: 0 }}>{emptyState}</TableCell></TableRow>}
          </TableBody>
        </Table>
      </TableContainer>
      {footer}
    </Paper>
  );
}
