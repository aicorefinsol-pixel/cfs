import { Alert, Button, Chip, Paper, Skeleton, Stack, Typography } from "@mui/material";
import { useEffect, useRef, useState } from "react";
import { Link as RouterLink, useLocation } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { returnStateFrom } from "../leadHub/returnTo";
import { fetchMoreFollowUps, followUpKey, followUpPath, sameSnapshot, useWorkspaceFollowUps, type FollowUpSection, type WorkspaceFollowUp } from "./rmWorkspaceApi";

const SECTIONS = [
  { key: "overdue", title: "Overdue", empty: "No overdue follow-ups.", color: "error" as const },
  { key: "today", title: "Due today", empty: "Nothing else is due today.", color: "warning" as const },
  { key: "upcoming", title: "Upcoming", empty: "No upcoming follow-ups.", color: "default" as const },
] as const;

export const BADGE: Record<WorkspaceFollowUp["lead_type"], string> = { DM_ASSIGNED: "DM Assigned", BUSINESS: "Business Lead" };

function Row({ item }: { item: WorkspaceFollowUp }) {
  const loc = useLocation();
  return (
    <li>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ alignItems: { sm: "center" }, justifyContent: "space-between" }}>
        <span>
          <Chip size="small" label={BADGE[item.lead_type]} color={item.lead_type === "BUSINESS" ? "primary" : "default"} variant="outlined" sx={{ mr: 1 }} />
          <strong>{item.ref}</strong> · {item.name}{item.phone ? ` · ${item.phone}` : ""}
          <Typography variant="body2" color="text.secondary" component="span" sx={{ ml: 1 }}>
            <DateTimeText value={item.due_at} />{item.note ? ` · ${item.note}` : item.outcome ? ` · last: ${item.outcome.replaceAll("_", " ").toLowerCase()}` : ""}
          </Typography>
        </span>
        <Button size="small" component={RouterLink} to={followUpPath(item)} state={returnStateFrom(loc)} aria-label={`Open ${item.ref}`}>Open</Button>
      </Stack>
    </li>
  );
}

type Extra = Record<FollowUpSection, WorkspaceFollowUp[]>;
const NO_EXTRA: Extra = { overdue: [], today: [], upcoming: [] };

/** Both kinds of follow-up in one place. Sections, counts and order come from the server (IST based). The server sends the first
 * rows of each bucket (its page size) and the EXACT count; "Load more" asks the same endpoint for the next rows of one bucket. */
export function CombinedFollowUps() {
  const q = useWorkspaceFollowUps();
  const [extra, setExtra] = useState<Extra>(NO_EXTRA);
  const [busy, setBusy] = useState<FollowUpSection | null>(null);
  const [failed, setFailed] = useState<FollowUpSection | null>(null);
  const asOf = q.data?.as_of;
  const current = useRef(asOf);
  current.current = asOf;
  // A refresh moves the boundaries (an item can become overdue or be completed), so extra pages belong to one snapshot only.
  useEffect(() => { setExtra(NO_EXTRA); setFailed(null); }, [asOf]);

  const loadMore = async (key: FollowUpSection, shown: number) => {
    if (!asOf) return;
    setBusy(key); setFailed(null);
    try {
      const more = await fetchMoreFollowUps(key, shown, asOf);
      // The server answers at the snapshot it was given. A different instant means it could not honour it (too old or invalid), so show a
      // fresh snapshot rather than mixing two.
      if (!sameSnapshot(more.as_of, asOf)) return void q.refetch();
      if (!current.current || !sameSnapshot(more.as_of, current.current)) return; // a refresh already replaced the snapshot while this loaded
      setExtra((e) => {
        const have = new Set([...(q.data?.[key] ?? []), ...e[key]].map(followUpKey));
        return { ...e, [key]: [...e[key], ...more[key].filter((i) => !have.has(followUpKey(i)))] };
      });
    } catch {
      setFailed(key);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Paper sx={{ p: 2 }} aria-label="Follow-ups dashboard">
      <Typography variant="h3" component="h2">Follow-ups</Typography>
      {q.isError && <ApiErrorAlert error={q.error} />}
      {q.isLoading && <Skeleton variant="rectangular" height={60} />}
      {q.data && (
        <>
          <Stack direction="row" spacing={1} sx={{ my: 1, flexWrap: "wrap", gap: 1 }}>
            {SECTIONS.map(({ key, title, color }) => <Chip key={key} label={`${title}: ${q.data.counts[key]}`} color={q.data.counts[key] && color !== "default" ? color : "default"} />)}
          </Stack>
          {q.data.counts.overdue + q.data.counts.today + q.data.counts.upcoming === 0 && <Alert severity="success">No follow-ups are scheduled.</Alert>}
          {SECTIONS.map(({ key, title, empty }) => {
            if (!(q.data.counts[key] > 0)) return null;
            const rows = [...q.data[key], ...extra[key]];
            const total = q.data.counts[key];
            return (
              <section key={key} aria-label={title}>
                <Typography variant="subtitle1" component="h3" sx={{ mt: 1 }}>{title} ({total})</Typography>
                <Stack component="ul" spacing={1} sx={{ m: 0, pl: 0, listStyle: "none" }} aria-label={empty}>
                  {rows.map((i) => <Row key={followUpKey(i)} item={i} />)}
                </Stack>
                {total > rows.length && (
                  <Stack direction="row" spacing={1} sx={{ mt: 1, alignItems: "center", flexWrap: "wrap" }}>
                    <Typography variant="body2" color="text.secondary" role="status">Showing {rows.length} of {total} {title.toLowerCase()} follow-ups</Typography>
                    <Button size="small" variant="outlined" disabled={busy !== null} onClick={() => void loadMore(key, rows.length)}>
                      {busy === key ? "Loading…" : "Load more"}
                    </Button>
                    {failed === key && <Typography variant="body2" color="error">Could not load more. Try again.</Typography>}
                  </Stack>
                )}
              </section>
            );
          })}
        </>
      )}
    </Paper>
  );
}
