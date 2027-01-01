/** Unread leads of the signed-in user. The server computes everything; this only reads the summary and reports that a
 * lead detail was opened. Polls every 60 seconds, so the badge stays current even where the WebSocket is unavailable. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { api, ApiError } from "../../api/apiClient";

export interface UnreadSummary {
  total: number;
  dm: number;
  business: number;
  dm_ids: number[];
  business_ids: number[];
}

export type LeadInboxKind = "dm" | "business";

export const UNREAD_KEY = ["lead-inbox", "summary"] as const;
export const POLL_MS = 60_000;
const NONE: UnreadSummary = { total: 0, dm: 0, business: 0, dm_ids: [], business_ids: [] };

export const leadInboxApi = {
  summary: () => api<UnreadSummary>("/lead-inbox/summary/"),
  markRead: (kind: LeadInboxKind, id: number) => api<void>(`/lead-inbox/${kind}/${id}/read/`, { method: "POST" }),
};

export function useUnreadLeads(): UnreadSummary {
  const q = useQuery({
    queryKey: UNREAD_KEY,
    queryFn: leadInboxApi.summary,
    retry: false,
    // 404 = the feature is switched off on the server: stop asking.
    refetchInterval: (query) => (query.state.error instanceof ApiError && query.state.error.status === 404 ? false : POLL_MS),
  });
  return q.data ?? NONE;
}

/** Call from a lead DETAIL page only (never a list): once the lead has loaded, mark that one lead read. */
export function useMarkLeadRead(kind: LeadInboxKind, id: number, loaded: boolean) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!loaded || !Number.isInteger(id) || id <= 0) return;
    // A failure leaves the lead unread, which is safe: it is marked the next time it is opened.
    leadInboxApi.markRead(kind, id).then(
      () => qc.invalidateQueries({ queryKey: UNREAD_KEY }),
      () => undefined,
    );
  }, [kind, id, loaded, qc]);
}
