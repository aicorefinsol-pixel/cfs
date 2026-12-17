/** Package 9: refresh redemption data when the backend announces a change over the existing socket.
 *
 * Events are SIGNALS only (ids, no data): nothing in a payload is written to the cache or trusted
 * for what a user may see - every screen refetches over REST, where the API checks permission. No
 * new socket: this subscribes to the app's single RealtimeProvider. Bursts are coalesced into one
 * invalidation, and a reconnect refreshes everything once, because events sent while the socket
 * was down are lost (the bell's 60 s polling remains the fallback when there is no socket at all). */
import { useQueryClient, type Query } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";

import { useRealtime, useRealtimeEvent } from "../../realtime/RealtimeProvider";

export const REDEMPTION_EVENT = "redemption.changed";
export const PORTFOLIO_UPDATE_EVENT = "portfolio_update.changed";
const COALESCE_MS = 150;
const REDEMPTION_KEYS = new Set(["requests", "request", "executions", "execution"]);
const PORTFOLIO_KEYS = new Set(["portfolio-updates", "review-items"]);

const isRedemption = (q: Query) => q.queryKey[0] === "redemptions" && REDEMPTION_KEYS.has(String(q.queryKey[1]));
const isPortfolio = (q: Query) => q.queryKey[0] === "redemptions" && PORTFOLIO_KEYS.has(String(q.queryKey[1]));
const isClientContext = (q: Query) => q.queryKey[0] === "client-flows"; // outflows and Net Flow
const isBell = (q: Query) => q.queryKey[0] === "notifications";

export function RedemptionRealtimeRefresh(): null {
  const qc = useQueryClient();
  const { status } = useRealtime();
  const wanted = useRef({ redemption: false, portfolio: false, money: false });
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const wasDown = useRef(false);

  const flush = useCallback(() => {
    timer.current = undefined;
    const w = wanted.current;
    wanted.current = { redemption: false, portfolio: false, money: false };
    if (w.redemption) void qc.invalidateQueries({ predicate: isRedemption });
    if (w.portfolio) void qc.invalidateQueries({ predicate: isPortfolio });
    if (w.money) void qc.invalidateQueries({ predicate: isClientContext });
    if (w.redemption || w.portfolio) void qc.invalidateQueries({ predicate: isBell }); // a notification may exist
  }, [qc]);

  const want = useCallback((patch: Partial<typeof wanted.current>) => {
    wanted.current = { ...wanted.current, ...patch };
    if (timer.current === undefined) timer.current = setTimeout(flush, COALESCE_MS);
  }, [flush]);

  useRealtimeEvent(REDEMPTION_EVENT, (event) => want({ redemption: true, money: event.data.execution != null }));
  useRealtimeEvent(PORTFOLIO_UPDATE_EVENT, () => want({ portfolio: true }));

  // Missed events: after the socket was lost and came back, refresh everything once.
  useEffect(() => {
    if (status === "reconnecting" || status === "closed") wasDown.current = true;
    if (status === "open" && wasDown.current) {
      wasDown.current = false;
      want({ redemption: true, portfolio: true, money: true });
    }
  }, [status, want]);

  useEffect(() => () => clearTimeout(timer.current), []);
  return null;
}
