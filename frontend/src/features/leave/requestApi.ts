/** Leave Management phase 4: leave requests. The backend decides everything (eligibility, notice,
 * balance, who may review); these calls only send what the person entered and show what the server
 * answers. While the module switch is off the access call answers 404: there is then no menu entry
 * and no screen. Balance is reserved only on approval, never on submission. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError } from "../../api/apiClient";

const P = "/leave";

export type RequestStatus =
  | "DRAFT" | "SUBMITTED" | "APPROVED" | "REJECTED" | "WITHDRAWN" | "PARTIALLY_REVOKED" | "REVOKED" | "COMPLETED";
export type DaySlot = "FULL" | "FIRST_HALF" | "SECOND_HALF";
export type ReminderMode = "ALL_DAYS" | "WORKING_DAYS";

export const SLOT_LABEL: Record<string, string> = { FULL: "Full day", FIRST_HALF: "First half", SECOND_HALF: "Second half" };
export const STATUS_LABEL: Record<string, string> = {
  DRAFT: "Draft", SUBMITTED: "Waiting for review", APPROVED: "Approved", REJECTED: "Rejected", WITHDRAWN: "Withdrawn",
  PARTIALLY_REVOKED: "Partly revoked", REVOKED: "Revoked", COMPLETED: "Completed",
  REQUESTED: "Requested", RESERVED: "Approved", TAKEN: "Taken", RELEASED: "Revoked",
};
export const NOTICE_LABEL: Record<string, string> = { NORMAL: "Normal notice", SHORT_NOTICE: "Short notice", RETROSPECTIVE: "Retrospective" };
export const CATEGORY_LABEL: Record<string, string> = { REGULAR: "Regular employee", HR: "HR employee", ADMIN: "Admin", BOSS: "Boss" };

export interface RequestAccess {
  enabled: boolean; can_submit: boolean; can_review: boolean; can_view_all: boolean; can_revoke: boolean;
  can_view_escalations: boolean; can_resolve_escalations: boolean; can_configure_reminders: boolean;
  reminder_mode: ReminderMode | null;
}

export interface EmployeeDay {
  id: number; leave_date: string; slot: DaySlot; days: string; charge_days: string; status: string; release_reason: string;
}
export interface EmployeeEvent {
  id: number; event_type: string; from_status: string; to_status: string; occurred_at: string; reason: string;
}
/** The employee's own view: no reviewer note, no revocation evidence, no digests, no category flags. */
export interface MyRequestRow {
  id: number; status: RequestStatus; version: number; leave_type_code: string; leave_type_name: string;
  first_date: string; last_date: string; total_days: string; notice_class: string; submitted_at: string;
}
export interface MyRequest extends MyRequestRow {
  charged_days: string; reason: string; evidence: string; decided_at: string | null; decision_reason: string;
  withdrawn_at: string | null; days_detail: EmployeeDay[]; events: EmployeeEvent[];
}

export interface ReviewRow {
  id: number; status: RequestStatus; version: number; employee: number; employee_name: string; employee_code: string | null;
  leave_type_code: string; leave_type_name: string; first_date: string; last_date: string; total_days: string;
  charged_days: string; notice_class: string; applicant_category: string; category_flags: string[];
  submitted_at: string; beyond_leaving_date: boolean; can_decide: boolean;
}
export interface ReviewDay {
  id: number; leave_date: string; slot: DaySlot; days: string; day_kind: string; charge_days: string; status: string;
  year_start: string; year_end: string; policy_version: number; policy_version_number: number; policy_digest: string;
  reserve_entry: number | null; consume_entry: number | null; release_entry: number | null;
  taken_at: string | null; released_at: string | null; release_reason: string; release_evidence: string;
}
export interface ReviewEvent {
  id: number; event_type: string; from_status: string; to_status: string; actor: number | null;
  actor_name: string | null; occurred_at: string; reason: string; detail: Record<string, unknown>;
}
export interface ReviewRequest extends ReviewRow {
  reason: string; evidence: string; reviewer_note: string; decision_reason: string;
  decided_by: number | null; decided_by_name: string | null; decided_at: string | null;
  notice_settings: Record<string, unknown>; notice_policy_digest: string;
  days_detail: ReviewDay[]; events: ReviewEvent[]; open_escalation: number | null;
}

export interface Escalation {
  id: number; request_id: number; status: string; reason_code: string; opened_at: string; resolved_at: string | null;
  resolution: string; resolution_note: string; resolved_by_name: string | null; employee_name: string;
  applicant_category: string; leave_type_code: string; first_date: string; last_date: string; request_status: string;
}

export interface SubmitInput {
  leave_type: string; days: { date: string; slot: DaySlot }[]; client_key: string; reason?: string; evidence?: string;
}

export const requestKeys = {
  access: ["leave", "requests", "access"] as const,
  mine: ["leave", "requests", "mine"] as const,
  myOne: (id: number) => ["leave", "requests", "mine", id] as const,
  review: ["leave", "requests", "review"] as const,
  all: (status: string) => ["leave", "requests", "all", status] as const,
  one: (id: number) => ["leave", "requests", "one", id] as const,
  escalations: (status: string) => ["leave", "requests", "escalations", status] as const,
  settings: ["leave", "requests", "settings"] as const,
};

export const requestApi = {
  access: () => api<RequestAccess>(`${P}/requests/access/`),
  mine: () => api<MyRequestRow[]>(`${P}/requests/`),
  myOne: (id: number) => api<MyRequest>(`${P}/requests/mine/${id}/`),
  submit: (body: SubmitInput) => api<MyRequest>(`${P}/requests/`, { method: "POST", body }),
  withdraw: (id: number, version: number) => api<MyRequest>(`${P}/requests/${id}/withdraw/`, { method: "POST", body: { version } }),
  review: () => api<ReviewRow[]>(`${P}/requests/review/`),
  all: (status: string) => api<ReviewRow[]>(`${P}/requests/all/`, { query: { status } }),
  one: (id: number) => api<ReviewRequest>(`${P}/requests/${id}/`),
  approve: (id: number, body: { version: number; note?: string }) => api<ReviewRequest>(`${P}/requests/${id}/approve/`, { method: "POST", body }),
  reject: (id: number, body: { version: number; reason: string; note?: string }) => api<ReviewRequest>(`${P}/requests/${id}/reject/`, { method: "POST", body }),
  revoke: (id: number, body: { version: number; reason: string; evidence: string; days?: number[] }) =>
    api<ReviewRequest>(`${P}/requests/${id}/revoke/`, { method: "POST", body }),
  escalations: (status: string) => api<Escalation[]>(`${P}/escalations/`, { query: { status } }),
  resolve: (id: number, note: string) => api<Escalation>(`${P}/escalations/${id}/resolve/`, { method: "POST", body: { note } }),
  settings: () => api<{ reminder_mode: ReminderMode }>(`${P}/requests/settings/`),
  setMode: (reminder_mode: ReminderMode) => api<{ reminder_mode: ReminderMode }>(`${P}/requests/settings/`, { method: "PUT", body: { reminder_mode } }),
};

/** A 404 means the module is switched off: no menu entry, no screens. */
export const moduleOff = (error: unknown) => error instanceof ApiError && error.status === 404;

export function useRequestAccess() {
  return useQuery({
    queryKey: requestKeys.access, queryFn: requestApi.access, staleTime: 60_000,
    retry: (count, error) => !moduleOff(error) && count < 2,
  });
}
export const useMyRequests = () => useQuery({ queryKey: requestKeys.mine, queryFn: requestApi.mine });
export const useMyRequest = (id: number | null) =>
  useQuery({ queryKey: requestKeys.myOne(id ?? 0), queryFn: () => requestApi.myOne(id as number), enabled: id !== null });
export const useReviewQueue = (enabled = true) => useQuery({ queryKey: requestKeys.review, queryFn: requestApi.review, enabled });
export const useAllRequests = (status: string, enabled = true) =>
  useQuery({ queryKey: requestKeys.all(status), queryFn: () => requestApi.all(status), enabled });
export const useReviewRequest = (id: number | null) =>
  useQuery({ queryKey: requestKeys.one(id ?? 0), queryFn: () => requestApi.one(id as number), enabled: id !== null });
export const useEscalations = (status: string, enabled = true) =>
  useQuery({ queryKey: requestKeys.escalations(status), queryFn: () => requestApi.escalations(status), enabled });
export const useReminderSettings = (enabled = true) =>
  useQuery({ queryKey: requestKeys.settings, queryFn: requestApi.settings, enabled });

/** A mutation that refreshes every request list afterwards (the server's answer is the truth). */
export function useRequestMutation<I, O>(call: (input: I) => Promise<O>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: call,
    onSettled: () => qc.invalidateQueries({ queryKey: ["leave", "requests"] }),
  });
}
