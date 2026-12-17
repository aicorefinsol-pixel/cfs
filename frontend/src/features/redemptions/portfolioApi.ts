/** Portfolio updates after a redemption (Package 8): types and endpoints. Everything answers 404
 * while REDEMPTIONS_ENABLED is off (the Action Center card also needs ACTION_CENTER_ENABLED). The
 * API never returns user, employee, recipient, review or revision ids; people appear by name. */
import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export type ObligationStatus = "OPEN" | "UNABLE" | "RESOLVED" | "CANCELLED";
export type ObligationKind = "REDEMPTION_UPDATE" | "CORRECTION";
export type ItemStatus = "PENDING" | "COVERED" | "VOIDED";

export interface PortfolioUpdate {
  id: number; kind: ObligationKind; status: ObligationStatus;
  client: { id: number; code: string; name: string }; responsible_rm: { name: string };
  pending_items: number; covered_items: number; outstanding_amount: string;
  next_followup_on: string | null; unable_reason: string; opened_at: string; closed_at: string | null; version: number;
  anchor_date: string | null; business_days_elapsed: number; stage_due: string | null; stage_due_number: number;
  last_stage: string; last_stage_at: string | null; no_recipient: boolean; overdue: boolean;
}
export interface PortfolioUpdateItem {
  id: number; kind: ObligationKind; status: ItemStatus; request: number; execution: number; reference: string;
  amount: string; execution_date: string; product_category: string; verified_at: string; frozen_rm_name: string;
  covered_at: string | null; voided_at: string | null; void_reason: string;
}
export interface PortfolioUpdateEvent {
  id: number; action: string; stage_key: string; from_status: string; to_status: string; reason: string; reference: string;
  actor_name: string; outcome: Record<string, string | number | boolean | null> | null; created_at: string;
}
export interface PortfolioUpdateDetail extends PortfolioUpdate {
  items: PortfolioUpdateItem[]; events: PortfolioUpdateEvent[]; can_mark_unable: boolean; can_resume: boolean;
}
export interface PortfolioUpdateFilters { page?: number; open?: boolean; status?: string; kind?: string; }

export interface ReviewRedemptionItem {
  id: number; kind: ObligationKind; status: ItemStatus; product_category: string; execution_date: string;
  amount: string; reference: string; declared: boolean; evidence_reference: string;
}
export interface ReviewRedemptionState {
  review_status: string; stage: string; can_declare: boolean; items: ReviewRedemptionItem[];
}

export interface ActionCenterPortfolioRow {
  id: number; kind: ObligationKind; status: ObligationStatus; client: { id: number; code: string; name: string };
  pending_items: number; outstanding_amount: string; oldest_outstanding_since: string | null; next_followup_on: string | null;
  business_days_elapsed: number; stage_due: string | null; last_stage: string; overdue: boolean; no_recipient: boolean;
}
export interface ActionCenterPortfolioCard {
  counts: { total: number; overdue: number; unable: number; no_recipient: number }; results: ActionCenterPortfolioRow[];
}

export const portfolioUpdatesApi = {
  list: (filters: PortfolioUpdateFilters) => api<Paginated<PortfolioUpdate>>("/portfolio-updates/", { query: { ...filters, open: filters.open ? 1 : undefined } }),
  get: (id: number) => api<PortfolioUpdateDetail>(`/portfolio-updates/${id}/`),
  unable: (id: number, input: { reason: string; next_followup_on: string; version: number }) =>
    api<PortfolioUpdate>(`/portfolio-updates/${id}/unable/`, { method: "POST", body: input }),
  resume: (id: number, version: number) => api<PortfolioUpdate>(`/portfolio-updates/${id}/resume/`, { method: "POST", body: { version } }),
  reviewItems: (reviewId: number) => api<ReviewRedemptionState>(`/redemptions/reviews/${reviewId}/items/`),
  declare: (reviewId: number, item: number, evidence_reference: string) =>
    api<ReviewRedemptionState>(`/redemptions/reviews/${reviewId}/declare/`, { method: "POST", body: { declarations: [{ item, evidence_reference }] } }),
  withdraw: (reviewId: number, item: number) =>
    api<ReviewRedemptionState>(`/redemptions/reviews/${reviewId}/withdraw/`, { method: "POST", body: { item } }),
  card: () => api<ActionCenterPortfolioCard>("/action-center/portfolio-updates/"),
};
