/** Portfolio-update screens: React Query keys and hooks. The server's answer replaces the cached
 * row after every action; the reminder clock (stage, overdue, next follow-up) is never computed
 * here. A 404 means the module is off (see `moduleOff`). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { portfolioUpdatesApi, type PortfolioUpdateFilters } from "./portfolioApi";
import { moduleOff } from "./queries";

const retry = (count: number, error: unknown) => !moduleOff(error) && count < 2;
/** A module-off 404 is final; any other failure is tried once more. */
const retryOnce = (count: number, error: unknown) => !moduleOff(error) && count < 1;

export const portfolioKeys = {
  list: (f: PortfolioUpdateFilters) => ["redemptions", "portfolio-updates", "list", f] as const,
  detail: (id: number) => ["redemptions", "portfolio-updates", "detail", id] as const,
  reviewItems: (reviewId: number) => ["redemptions", "review-items", reviewId] as const,
  card: ["redemptions", "portfolio-updates", "card"] as const,
};

export const usePortfolioUpdates = (f: PortfolioUpdateFilters) =>
  useQuery({ queryKey: portfolioKeys.list(f), queryFn: () => portfolioUpdatesApi.list(f), retry: retryOnce });
export const usePortfolioUpdate = (id: number) =>
  useQuery({ queryKey: portfolioKeys.detail(id), queryFn: () => portfolioUpdatesApi.get(id), enabled: id > 0, retry: retryOnce });
export const useReviewItems = (reviewId: number) =>
  useQuery({ queryKey: portfolioKeys.reviewItems(reviewId), queryFn: () => portfolioUpdatesApi.reviewItems(reviewId), retry: retryOnce });
export const useActionCenterPortfolioCard = (enabled: boolean) =>
  useQuery({ queryKey: portfolioKeys.card, queryFn: portfolioUpdatesApi.card, enabled, retry });

function useRefresh() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "redemptions" && q.queryKey[1] === "portfolio-updates" });
}

export function useMarkUnable(id: number) {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (input: { reason: string; next_followup_on: string; version: number }) => portfolioUpdatesApi.unable(id, input),
    onSuccess: () => refresh(),
  });
}
export function useResume(id: number) {
  const refresh = useRefresh();
  return useMutation({ mutationFn: (version: number) => portfolioUpdatesApi.resume(id, version), onSuccess: () => refresh() });
}

export function useDeclare(reviewId: number) {
  const qc = useQueryClient();
  const done = (state: unknown) => { qc.setQueryData(portfolioKeys.reviewItems(reviewId), state); };
  return {
    declare: useMutation({ mutationFn: (v: { item: number; evidence: string }) => portfolioUpdatesApi.declare(reviewId, v.item, v.evidence), onSuccess: done }),
    withdraw: useMutation({ mutationFn: (item: number) => portfolioUpdatesApi.withdraw(reviewId, item), onSuccess: done }),
  };
}
