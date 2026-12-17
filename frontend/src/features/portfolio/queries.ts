/** Product Master: React Query keys and hooks. The server is the only source of truth. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError } from "../../api/apiClient";
import {
  portfolioProductsApi, type PortfolioProduct, type ProductActionInput, type ProductCreateInput, type ProductFilters,
  type ProductUpdateInput,
} from "./productsApi";

export const productKeys = {
  access: ["portfolio-products", "access"] as const,
  list: (f: ProductFilters) => ["portfolio-products", "list", f] as const,
  history: (id: number) => ["portfolio-products", "history", id] as const,
};

/** A 404 means the baseline flag is off: no menu entry, no screen. */
export const featureOff = (error: unknown) => error instanceof ApiError && error.status === 404;

/** The server's own answer about this person. Never derived from /me's permission list: a Boss
 * inherits the Admin permissions but is refused by the server. `enabled` only saves requests
 * (the menu passes false for people who can never manage products); it never grants anything. */
export function useProductAccess(enabled = true) {
  return useQuery({
    queryKey: productKeys.access, queryFn: portfolioProductsApi.access, staleTime: 60_000, enabled,
    retry: (count, error) => !featureOff(error) && count < 2,
  });
}

export const useProducts = (f: ProductFilters, enabled = true) =>
  useQuery({ queryKey: productKeys.list(f), queryFn: () => portfolioProductsApi.list(f), enabled });
export const useProductHistory = (id: number | null) =>
  useQuery({ queryKey: productKeys.history(id ?? 0), queryFn: () => portfolioProductsApi.history(id as number), enabled: id !== null });

function useAfterChange() {
  const qc = useQueryClient();
  return (row: PortfolioProduct) => Promise.all([
    qc.invalidateQueries({ queryKey: ["portfolio-products", "list"] }),
    qc.invalidateQueries({ queryKey: productKeys.history(row.id) }),
  ]);
}

export function useCreateProduct() {
  const after = useAfterChange();
  return useMutation({ mutationFn: (i: ProductCreateInput) => portfolioProductsApi.create(i), onSuccess: after });
}
export function useUpdateProduct() {
  const after = useAfterChange();
  return useMutation({ mutationFn: ({ id, ...i }: ProductUpdateInput & { id: number }) => portfolioProductsApi.update(id, i), onSuccess: after });
}
export function useDeactivateProduct() {
  const after = useAfterChange();
  return useMutation({ mutationFn: ({ id, ...i }: ProductActionInput & { id: number }) => portfolioProductsApi.deactivate(id, i), onSuccess: after });
}
export function useReactivateProduct() {
  const after = useAfterChange();
  return useMutation({ mutationFn: ({ id, ...i }: ProductActionInput & { id: number }) => portfolioProductsApi.reactivate(id, i), onSuccess: after });
}
