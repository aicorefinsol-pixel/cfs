/** Portfolio Package 3: React Query keys and hooks. The server is the only source of truth. */
import { useQuery } from "@tanstack/react-query";

import { featureOff } from "./queries";
import { portfolioChangesApi } from "./changesApi";

export const changesKeys = {
  access: ["portfolio-reviews", "access"] as const,
  categories: ["portfolio-reviews", "categories"] as const,
  products: (q: string) => ["portfolio-reviews", "products", q] as const,
  review: (id: number) => ["portfolio-changes", "review", id] as const,
  tasks: (status: string) => ["portfolio-changes", "tasks", status] as const,
  task: (id: number) => ["portfolio-changes", "task", id] as const,
  reviews: (status: string) => ["portfolio-changes", "reviews", status] as const,
  cancellations: (status: string) => ["portfolio-changes", "cancellations", status] as const,
  escalations: (status: string) => ["portfolio-changes", "escalations", status] as const,
};

/** The server's own answer (404 = the feature is off: nothing new is shown and the legacy screens stay). */
export function usePortfolioAccess() {
  return useQuery({
    queryKey: changesKeys.access, queryFn: portfolioChangesApi.access, staleTime: 60_000,
    retry: (count, error) => !featureOff(error) && count < 2,
  });
}
