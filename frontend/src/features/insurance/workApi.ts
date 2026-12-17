/** Insurance work API. Reviewer shapes are returned only to eligible Insurance verifiers without
 * Digital Marketing access; oversight rows carry no client information. */
import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export type WorkStatus = "PENDING" | "ASSIGNED" | "PROCESSING" | "VERIFIED" | "RETURNED" | "CORRECTION_REQUIRED" | "CANCELLED";
export type WorkView = "mine" | "completed";

export interface WorkBase {
  id: number; kind: "NEW_BUSINESS" | "LEGACY_REVIEW"; kind_label: string; status: WorkStatus; status_label: string;
  product: string; submitted_at: string; waiting_days: number; next_action: string; version: number;
}
export interface WorkRow extends WorkBase { client_code: string; client_name: string; rm_name: string; }
export interface OversightRow extends WorkBase { attention: "" | "NO_REVIEWER" | "ACCESS_REQUIRED" | "OVERDUE"; assignee_name: string | null; access_resolution: "MANAGER_CAN_RESOLVE" | "NOBODY_CAN_RESOLVE" | null; }
export interface WorkSummary { open: number; unassigned: number; legacy_open: number; }
export interface Candidate { id: number; name: string; mobile: string; email: string; created_at: string; matched_on: string[]; already_verified: boolean; identity_changed: boolean; }
/** `name` is null for a record outside the manager's own reach: only number and owner are sent. */
export interface BlockingRecord { id: number; name: string | null; owner_name: string | null; version: number; reviewers: HandoverChoice[]; }
export interface AccessRequest { work_item: number; waiting_days: number; records: BlockingRecord[]; }
export interface AccessGrantInput { insurance_client: number; client_version: number; reviewer: number; reason: string; }
export interface WorkState { id: number; status: WorkStatus; status_label: string; attention: string; }
export interface HandoverChoice { id: number; full_name: string; }
export interface CrmLink {
  /** The record is null when the reader cannot ordinarily open it. */
  id: number; work_item: number; insurance_client: number | null; insurance_client_name: string | null; client_code: string; crm_transaction: number;
  method: string; method_label: string; status: "ACTIVE" | "REVOKED"; evidence_ref: string; note: string; can_revoke: boolean;
  verified_by_name: string | null; verified_at: string | null; revoked_by_name: string | null; revoked_at: string | null; revoke_reason: string;
}
export interface WorkDetail extends WorkBase {
  crm: { client_code: string; name: string; mobile: string; email: string; rm_name: string; transaction: number; transaction_date: string; amount: string; frequency: string; reference: string; description: string };
  can_decide: boolean; blocked_reason: string | null; legacy_record: Candidate | null; candidates: Candidate[]; links: CrmLink[];
  history: { event_type: string; actor_name: string | null; reason: string; created_at: string }[];
}
export interface SweepResult { created: number; completed: number; assigned: number; reassigned: number; escalated: number; cancelled: number; failed: number; deferred: number; uncreated: number; }
export interface IdentityProof { same_person_confirmed: boolean; evidence_ref: string; note?: string; }

const post = <T,>(path: string, body?: unknown) => api<T>(path, { method: "POST", body });

export const insuranceWorkApi = {
  list: (view: WorkView, page: number) => api<Paginated<WorkRow>>("/insurance/work/", { query: { view, page } }),
  summary: () => api<WorkSummary>("/insurance/work/summary/"),
  detail: (id: number) => api<WorkDetail>(`/insurance/work/${id}/`),
  start: (id: number, version: number) => post<WorkRow>(`/insurance/work/${id}/start/`, { version }),
  createRecord: (id: number, version: number, note: string) => post<WorkRow>(`/insurance/work/${id}/create-record/`, { version, note }),
  verifyRecord: (id: number, version: number, insurance_client: number, proof: IdentityProof) =>
    post<WorkRow>(`/insurance/work/${id}/verify-record/`, { version, insurance_client, ...proof }),
  confirmLegacy: (id: number, version: number, proof: IdentityProof) => post<WorkRow>(`/insurance/work/${id}/confirm-legacy/`, { version, ...proof }),
  rejectLegacy: (id: number, version: number, reason: string) => post<WorkRow>(`/insurance/work/${id}/reject-legacy/`, { version, reason }),
  returnItem: (id: number, version: number, reason: string) => post<WorkRow>(`/insurance/work/${id}/return/`, { version, reason }),
  applyVerified: (id: number, version: number, insurance_client: number) => post<WorkRow>(`/insurance/work/${id}/apply-verified/`, { version, insurance_client }),
  accessRequests: (page = 1) => api<Paginated<AccessRequest>>("/insurance/work/access-requests/", { query: { page } }),
  grantAccess: (itemId: number, input: AccessGrantInput) => post<WorkState>(`/insurance/work/access-requests/${itemId}/grant/`, input),
  handoverChoices: (clientId: number) => api<HandoverChoice[]>(`/insurance/clients/${clientId}/handover/`),
  handOver: (clientId: number, version: number, responsible_employee: number, reason: string) =>
    post<{ version: number }>(`/insurance/clients/${clientId}/handover/`, { version, responsible_employee, reason }),
  revoke: (linkId: number, reason: string) => post<WorkRow>(`/insurance/crm-links/${linkId}/revoke/`, { reason }),
  recordLinks: (clientId: number) => api<CrmLink[]>(`/insurance/clients/${clientId}/crm-links/`),
  oversight: (page = 1) => api<Paginated<OversightRow>>("/insurance/work-oversight/", { query: { page } }),
  runOversight: () => post<SweepResult>("/insurance/work-oversight/run/"),
  reassign: (id: number) => post<OversightRow>(`/insurance/work-oversight/${id}/reassign/`),
};
