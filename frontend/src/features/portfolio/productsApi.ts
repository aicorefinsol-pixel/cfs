/** Portfolio Product Master (Phase 1): types and endpoints. The backend answers 404 to everything
 * here while PORTFOLIO_BASELINE_ENABLED is off, and 403 to anyone who is not an Admin who is not
 * a Boss holder - whatever this screen shows. */
import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export interface ProductAccess { can_manage: boolean; }

export interface PortfolioProduct {
  id: number; code: string; name: string; product_type: string; category: number; category_code: string; category_name: string;
  provider: string; plan: string; option: string; exit_load_disclosure: string; is_active: boolean; version: number;
  created_by_name: string | null; created_at: string; updated_by_name: string | null; updated_at: string; last_reason: string;
}
export interface ProductEvent {
  id: number; version: number; action: string; actor_name: string | null; reason: string;
  snapshot_old: Record<string, unknown> | null; snapshot_new: Record<string, unknown>; created_at: string;
}
export interface ProductFilters { page?: number; active?: "1" | "0"; product_type?: string; q?: string; }
export interface ProductCreateInput {
  code: string; name: string; product_type: string; category: number; provider: string; plan: string; option: string;
  exit_load_disclosure: string; reason: string;
}
export interface ProductUpdateInput { version: number; reason: string; name?: string; exit_load_disclosure?: string; }
export interface ProductActionInput { version: number; reason: string; }

const BASE = "/portfolio-products";

export const portfolioProductsApi = {
  access: () => api<ProductAccess>(`${BASE}/access/`),
  list: (filters: ProductFilters) => api<Paginated<PortfolioProduct>>(`${BASE}/`, { query: { ...filters } }),
  create: (input: ProductCreateInput) => api<PortfolioProduct>(`${BASE}/`, { method: "POST", body: input }),
  update: (id: number, input: ProductUpdateInput) => api<PortfolioProduct>(`${BASE}/${id}/`, { method: "PATCH", body: input }),
  deactivate: (id: number, input: ProductActionInput) => api<PortfolioProduct>(`${BASE}/${id}/deactivate/`, { method: "POST", body: input }),
  reactivate: (id: number, input: ProductActionInput) => api<PortfolioProduct>(`${BASE}/${id}/reactivate/`, { method: "POST", body: input }),
  history: (id: number) => api<ProductEvent[]>(`${BASE}/${id}/history/`),
};
