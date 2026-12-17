/** Redemption requests and executions (Package 7): types and endpoints. The backend answers 404 to
 * everything here while REDEMPTIONS_ENABLED is off. Amounts arrive as JSON numbers. */
import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export type RequestStatus = "SUBMITTED" | "RETURNED" | "APPROVED" | "REJECTED" | "CANCELLED" | "CLOSED";
export type ExecutionStatus = "RECORDED" | "VERIFIED" | "REJECTED" | "VOIDED";
export type RequestSource = "RM_REQUEST" | "OPS_ON_BEHALF" | "OPS_RECORDED_EXECUTED";

export interface RedemptionAccess { can_handle: boolean; is_rm: boolean; can_create: boolean; can_view: boolean; }
export interface RedemptionPerson { name: string; }
export interface RedemptionClient { id: number; code: string; name: string; }
export interface RedemptionAmounts {
  requested: string; approved: string | null; reserved: string; verified: string; pending: string; remaining: string | null; // money arrives as 2-decimal strings
}
export interface RedemptionEvent {
  id: number; action: string; from_status: string; to_status: string; actor: RedemptionPerson; reason: string;
  reference: string; exception_kind: string; exception_reason: string; exception_reference: string; created_at: string;
}
export interface RedemptionExecution {
  id: number; request: number; status: ExecutionStatus; amount: string; execution_date: string; reference: string;
  evidence_note: string; submitted_by_name: string; submitted_at: string; verified_by_name: string | null; verified_at: string | null;
  decision_note: string; decision_ref: string; voided_by_name: string | null; voided_at: string | null; void_reason: string;
  version: number; client: RedemptionClient; product_category: string;
  can_verify: boolean; can_reject: boolean; can_void: boolean;
}
export interface RedemptionExecutionDetail extends RedemptionExecution { events: RedemptionEvent[]; }
export interface RedemptionRequest {
  id: number; status: RequestStatus; source: RequestSource; client: RedemptionClient; product_category: string;
  request_date: string; note: string; prior_auth_ref: string; prior_auth_date: string | null; rm: RedemptionPerson;
  initiated_by_name: string; initiated_at: string; decided_by_name: string | null; decided_at: string | null; decision_note: string;
  decision_ref: string; closed_by_name: string | null; closed_at: string | null; close_reason: string; version: number;
  amounts: RedemptionAmounts;
  can_approve: boolean; can_return: boolean; can_reject: boolean; can_resubmit: boolean; can_cancel: boolean;
  can_close: boolean; can_record_execution: boolean;
}
export interface RedemptionRequestDetail extends RedemptionRequest { executions: RedemptionExecution[]; events: RedemptionEvent[]; }

export interface RequestFilters { page?: number; status?: string; awaiting_verification?: boolean; client?: number; }
export interface ExecutionFilters { page?: number; status?: string; request?: number; }

export interface CreateRequestInput {
  client: number; product_category: string; requested_amount: string; request_date?: string | null; note?: string;
  source?: string | null; prior_auth_ref?: string; prior_auth_date?: string | null;
}
export interface ApproveInput { version: number; approved_amount: string; note?: string; decision_ref?: string; exception_reason?: string; exception_reference?: string; }
export interface ReasonInput { version: number; reason: string; exception_reason?: string; exception_reference?: string; }
export interface ResubmitInput { version: number; requested_amount?: string; product_category?: string; note?: string; }
export interface RecordInput { amount: string; execution_date: string; reference: string; evidence_note?: string; }
export interface VerifyInput { version: number; note?: string; decision_ref?: string; exception_reason?: string; exception_reference?: string; }

const BASE = "/redemptions";
export const redemptionsApi = {
  access: () => api<RedemptionAccess>(`${BASE}/access/`),
  requests: (filters: RequestFilters) => api<Paginated<RedemptionRequest>>(`${BASE}/requests/`, { query: { ...filters, awaiting_verification: filters.awaiting_verification ? 1 : undefined } }),
  request: (id: number) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/`),
  create: (input: CreateRequestInput) => api<RedemptionRequestDetail>(`${BASE}/requests/`, { method: "POST", body: input }),
  approve: (id: number, input: ApproveInput) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/approve/`, { method: "POST", body: input }),
  returnBack: (id: number, input: ReasonInput) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/return/`, { method: "POST", body: input }),
  reject: (id: number, input: ReasonInput) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/reject/`, { method: "POST", body: input }),
  resubmit: (id: number, input: ResubmitInput) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/resubmit/`, { method: "POST", body: input }),
  cancel: (id: number, input: ReasonInput) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/cancel/`, { method: "POST", body: input }),
  close: (id: number, input: ReasonInput) => api<RedemptionRequestDetail>(`${BASE}/requests/${id}/close/`, { method: "POST", body: input }),
  record: (id: number, input: RecordInput) => api<RedemptionExecutionDetail>(`${BASE}/requests/${id}/executions/`, { method: "POST", body: input }),
  executions: (filters: ExecutionFilters) => api<Paginated<RedemptionExecution>>(`${BASE}/executions/`, { query: { ...filters } }),
  execution: (id: number) => api<RedemptionExecutionDetail>(`${BASE}/executions/${id}/`),
  verify: (id: number, input: VerifyInput) => api<RedemptionExecutionDetail>(`${BASE}/executions/${id}/verify/`, { method: "POST", body: input }),
  rejectExecution: (id: number, input: ReasonInput) => api<RedemptionExecutionDetail>(`${BASE}/executions/${id}/reject/`, { method: "POST", body: input }),
  void: (id: number, input: ReasonInput) => api<RedemptionExecutionDetail>(`${BASE}/executions/${id}/void/`, { method: "POST", body: input }),
};
