/** Month-wise renewal calendar. Counts and cases come from the server (same scope as the renewal
 * dashboard); the screen never decides what is overdue. */
import { Button, Paper, Stack, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { leadHubApi } from "./leadHubApi";

const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function RenewalCalendarPage() {
  const [month, setMonth] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["leadhub", "renewal-calendar", month], queryFn: () => leadHubApi.renewalCalendar(month) });
  const d = q.data;
  const cells: (number | null)[] = d ? [...Array(d.first_weekday).fill(null), ...Array.from({ length: d.days_in_month }, (_, i) => i + 1)] : [];
  const day = d?.days.find((x) => x.date === picked);
  return (
    <Stack spacing={2}>
      <Typography variant="h2" component="h1">Renewal calendar</Typography>
      <ApiErrorAlert error={q.error} />
      {d && (
        <>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <Button size="small" onClick={() => { setMonth(d.previous); setPicked(null); }}>Previous</Button>
            <Typography variant="h3" component="h2" aria-live="polite">{d.label}</Typography>
            <Button size="small" onClick={() => { setMonth(d.next); setPicked(null); }}>Next</Button>
            <Typography variant="body2">
              Due {d.summary.total} · Open {d.summary.open} · Renewed {d.summary.renewed} · Declined {d.summary.declined} · Lost {d.summary.lost} · Overdue {d.summary.overdue}
            </Typography>
          </Stack>
          <Paper sx={{ p: 1, display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", gap: 0.5 }} role="grid" aria-label="Renewals by due date">
            {WEEK.map((w) => <Typography key={w} variant="caption" sx={{ fontWeight: 700 }}>{w}</Typography>)}
            {cells.map((n, i) => {
              if (n === null) return <div key={`b${i}`} />;
              const date = `${d.month}-${String(n).padStart(2, "0")}`;
              const x = d.days.find((y) => y.date === date);
              return (
                <Button key={date} variant={picked === date ? "contained" : "outlined"} size="small" disabled={!x || x.total === 0}
                  onClick={() => setPicked(date)} aria-label={`${date}: ${x?.total ?? 0} renewals due, ${x?.overdue ?? 0} overdue`}
                  color={x && x.overdue > 0 ? "error" : "primary"} sx={{ flexDirection: "column", minHeight: 56 }}>
                  <span>{n}</span>{x && x.total > 0 && <span>{x.total}</span>}
                </Button>
              );
            })}
          </Paper>
          {day && (
            <Paper sx={{ p: 2 }}>
              <Typography variant="h3" component="h2">Due on {day.date}</Typography>
              {day.cases.map((c) => (
                <Typography key={c.id} variant="body2">
                  <RouterLink to={`/insurance/renewals/cases/${c.id}`}>{String(c.policy.policy_number ?? `Case ${c.id}`)}</RouterLink> · {c.status_label} · {c.assigned_to?.full_name ?? "unassigned"}{c.overdue_at ? " · overdue" : ""}
                </Typography>
              ))}
            </Paper>
          )}
        </>
      )}
    </Stack>
  );
}
