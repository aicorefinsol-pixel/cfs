import { Button, Paper, Skeleton, Stack, Typography } from "@mui/material";
import { useNavigate } from "react-router-dom";

import type { FollowupItem, FollowupQueue } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { useFollowUps } from "./queries";

const SECTIONS: { key: keyof Pick<FollowupQueue, "today" | "overdue" | "upcoming">; title: string; empty: string }[] = [
  { key: "today", title: "Due today", empty: "Nothing else is due today." },
  { key: "overdue", title: "Overdue", empty: "No overdue follow-ups." },
  { key: "upcoming", title: "Upcoming", empty: "No upcoming follow-ups." },
];

function Row({ item }: { item: FollowupItem }) {
  const navigate = useNavigate();
  return (
    <li>
      <Stack direction="row" spacing={2} sx={{ alignItems: "center", justifyContent: "space-between" }}>
        <span>
          <strong>{item.ref}</strong> · {item.name} · {item.phone}
          <Typography variant="body2" color="text.secondary" component="span" sx={{ ml: 1 }}>
            <DateTimeText value={item.next_followup_at} />{item.last_outcome_label ? ` · last: ${item.last_outcome_label}` : ""}
          </Typography>
        </span>
        <Button size="small" onClick={() => navigate(`/my-leads/${item.lead_id}`)} aria-label={`Open ${item.ref}`}>Open</Button>
      </Stack>
    </li>
  );
}

/** The RM's follow-ups for leads assigned to them now. Sections come from the server (IST based). */
export function FollowUpQueue() {
  const q = useFollowUps();
  return (
    <Paper sx={{ p: 2 }} aria-label="Follow-up queue">
      <Typography variant="h3" component="h2">Follow-ups</Typography>
      {q.isError && <ApiErrorAlert error={q.error} />}
      {q.isLoading && <Skeleton variant="rectangular" height={60} />}
      {q.data && SECTIONS.map(({ key, title, empty }) => (
        <section key={key} aria-label={title}>
          <Typography variant="subtitle1" component="h3" sx={{ mt: 1 }}>{title} ({q.data.counts[key]})</Typography>
          {q.data[key].length === 0
            ? <Typography color="text.secondary">{empty}</Typography>
            : <Stack component="ul" spacing={1} sx={{ m: 0, pl: 2, listStyle: "none" }}>{q.data[key].map((i) => <Row key={i.call_id} item={i} />)}</Stack>}
        </section>
      ))}
    </Paper>
  );
}
