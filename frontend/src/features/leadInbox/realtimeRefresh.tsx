/** Refresh the unread summary when the server says it changed. The event is a signal only. Bursts (bulk assignment) are
 * coalesced, and a reconnect refreshes once; the 60 s polling in useUnreadLeads is the fallback without a socket. */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";

import { useRealtime, useRealtimeEvent } from "../../realtime/RealtimeProvider";
import { UNREAD_KEY } from "./leadInbox";

export const LEAD_INBOX_EVENT = "lead_inbox.changed";
const COALESCE_MS = 300;

export function LeadInboxRealtimeRefresh(): null {
  const qc = useQueryClient();
  const { status } = useRealtime();
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const wasDown = useRef(false);

  const want = useCallback(() => {
    if (timer.current !== undefined) return;
    timer.current = setTimeout(() => {
      timer.current = undefined;
      void qc.invalidateQueries({ queryKey: UNREAD_KEY });
    }, COALESCE_MS);
  }, [qc]);

  useRealtimeEvent(LEAD_INBOX_EVENT, want);

  useEffect(() => {
    if (status === "reconnecting" || status === "closed") wasDown.current = true;
    if (status === "open" && wasDown.current) {
      wasDown.current = false;
      want();
    }
  }, [status, want]);

  useEffect(() => () => clearTimeout(timer.current), []);
  return null;
}
