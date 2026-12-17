import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/apiClient";

/** One row of the combined follow-up dashboard. The two follow-up models stay separate on the server; only the read is joined. */
export interface WorkspaceFollowUp {
  lead_type: "DM_ASSIGNED" | "BUSINESS";
  lead_id: number; ref: string; name: string; phone: string; city: string; product: string | null;
  due_at: string; call_id: number | null; followup_id: number | null; note: string; outcome: string | null;
}
export interface WorkspaceFollowUps {
  as_of: string;
  counts: { overdue: number; today: number; upcoming: number };
  overdue: WorkspaceFollowUp[]; today: WorkspaceFollowUp[]; upcoming: WorkspaceFollowUp[];
}

export const rmWorkspaceKeys = { followUps: ["rm-workspace", "follow-ups"] as const };
export type FollowUpSection = "overdue" | "today" | "upcoming";
/** The next page of ONE bucket, classified at the SAME instant as the first page: the `as_of` the server sent is sent back, so the
 * buckets cannot shift between requests. Counts, ordering and the employee scope are decided by the server as for the first page. */
export const fetchMoreFollowUps = (section: FollowUpSection, offset: number, asOf: string) =>
  api<WorkspaceFollowUps>(`/rm-workspace/follow-ups/?section=${section}&offset=${offset}&as_of=${encodeURIComponent(asOf)}`);
/** Same instant? (compared as times, not as text, so a different but equivalent rendering of the timestamp is not a new snapshot.) */
export const sameSnapshot = (a: string, b: string) => new Date(a).getTime() === new Date(b).getTime();
export const followUpKey = (i: Pick<WorkspaceFollowUp, "lead_type" | "call_id" | "followup_id">) => `${i.lead_type}-${i.call_id ?? i.followup_id}`;

export const useWorkspaceFollowUps = () => useQuery({
  queryKey: rmWorkspaceKeys.followUps, queryFn: () => api<WorkspaceFollowUps>("/rm-workspace/follow-ups/"), refetchInterval: 60000,
});

/** Where a follow-up opens: a DM lead's own page, or the Business lead's work tab. */
export const followUpPath = (r: Pick<WorkspaceFollowUp, "lead_type" | "lead_id">) =>
  r.lead_type === "DM_ASSIGNED" ? `/my-leads/${r.lead_id}` : `/business-leads/${r.lead_id}/work`;
