/** The requirement's single end-to-end SLA countdown. The server sends `seconds_remaining` (working
 * time left) and `server_now`; the browser only ticks the display from that anchor. Overdue, on-hold
 * and done states are decided by the server, never by this component. */
import { Chip } from "@mui/material";
import { useEffect, useState } from "react";

import type { SlaView } from "./types";

export function fmtDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  return h > 0 ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

export function SlaChip({ sla }: { sla: SlaView }) {
  const [elapsed, setElapsed] = useState(0);
  const running = sla.state === "RUNNING";
  useEffect(() => {
    if (!running) return;
    setElapsed(0);
    const t = window.setInterval(() => setElapsed((e) => e + 1), 1000);
    return () => window.clearInterval(t);
  }, [running, sla.seconds_remaining, sla.server_now]);
  switch (sla.state) {
    case "DONE": return <Chip size="small" color="success" label="Completed on time" />;
    case "DONE_LATE": return <Chip size="small" color="warning" label={`Completed ${fmtDuration(sla.overdue_seconds)} late`} />;
    case "CANCELLED": return <Chip size="small" label="Cancelled" />;
    case "ON_HOLD": return <Chip size="small" color="info" label={`SLA on hold (${fmtDuration(sla.seconds_remaining)} left when paused)`} />;
    case "OVERDUE": return <Chip size="small" color="error" label={`Overdue ${fmtDuration(sla.overdue_seconds)}`} />;
    default: {
      const left = Math.max(0, sla.seconds_remaining - elapsed);
      return <Chip size="small" color={left < 4 * 3600 ? "warning" : "info"} label={`${fmtDuration(left)} left`} />;
    }
  }
}
