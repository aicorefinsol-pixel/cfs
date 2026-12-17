/** Live SLA countdown. The server sends `seconds_remaining` and `server_now`; the browser only ticks
 * the display from that anchor each second. Whether a stage is overdue is decided by the server
 * (state OVERDUE); the browser never flags or clears it. */
import { Chip } from "@mui/material";
import { useEffect, useState } from "react";

import { fmtRemaining, type SlaClock } from "./leadHubApi";

export function SlaClockChip({ sla }: { sla: SlaClock }) {
  const [elapsed, setElapsed] = useState(0);
  const running = sla.state === "RUNNING";
  useEffect(() => {
    if (!running) return;
    setElapsed(0);
    const t = window.setInterval(() => setElapsed((e) => e + 1), 1000);
    return () => window.clearInterval(t);
  }, [running, sla.seconds_remaining, sla.server_now]);
  if (sla.state === "DONE") return <Chip size="small" color="success" label={`${sla.label}: on time`} />;
  if (sla.state === "DONE_LATE") return <Chip size="small" color="warning" label={`${sla.label}: done late`} />;
  if (sla.state === "STOPPED") return <Chip size="small" label={`${sla.label}: stopped (lead closed as Not Interested)`} />;
  if (sla.state === "STOPPED_OVERDUE") return <Chip size="small" color="warning" label={`${sla.label}: stopped after going overdue`} />;
  if (sla.state === "OVERDUE") return <Chip size="small" color="error" label={`${sla.label}: overdue ${fmtRemaining(sla.overdue_seconds)}`} />;
  const left = Math.max(0, sla.seconds_remaining - elapsed);
  return <Chip size="small" color={left < 1800 ? "warning" : "info"} label={`${sla.label}: ${fmtRemaining(left)} left`} />;
}
