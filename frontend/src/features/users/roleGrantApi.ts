import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export type RoleGrantStatus = "PENDING" | "APPROVED" | "REJECTED" | "EXECUTED";
export type RoleGrantEvent = "REQUESTED" | "APPROVED" | "REJECTED" | "EXECUTED";

export interface PersonRef { id: number; full_name: string; }

export interface RoleGrantHistoryEntry { event: RoleGrantEvent; actor: PersonRef; at: string; note: string; }

export interface RoleGrantRequest {
  id: number;
  status: RoleGrantStatus;
  requested_role: "Insurance Manager";
  reason: string;
  target: { id: number; full_name: string; email: string; department: string | null };
  requested_by: PersonRef;
  created_at: string;
  decided_by: PersonRef | null;
  decided_at: string | null;
  decision_note: string;
  executed_by: PersonRef | null;
  executed_at: string | null;
  version: number;
  history: RoleGrantHistoryEntry[];
  can_approve: boolean;
  can_reject: boolean;
  can_execute: boolean;
}

export const ROLE_GRANT_STATUS_LABEL: Record<RoleGrantStatus, string> = {
  PENDING: "Pending",
  APPROVED: "Approved - awaiting execution",
  REJECTED: "Rejected",
  EXECUTED: "Executed",
};

export const ROLE_GRANT_STATUS_COLOR: Record<RoleGrantStatus, "warning" | "info" | "error" | "success"> = {
  PENDING: "warning",
  APPROVED: "info",
  REJECTED: "error",
  EXECUTED: "success",
};

export const ROLE_GRANT_KEY = "role-grant-requests";

export const roleGrantApi = {
  list: (params: { status: RoleGrantStatus; page?: number }) =>
    api<Paginated<RoleGrantRequest>>("/users/role-grant-requests/", { query: { ...params } }),
  get: (id: number) => api<RoleGrantRequest>(`/users/role-grant-requests/${id}/`),
  create: (input: { user: number; reason: string }) =>
    api<RoleGrantRequest>("/users/role-grant-requests/", { method: "POST", body: input }),
  approve: (id: number, note?: string) =>
    api<RoleGrantRequest>(`/users/role-grant-requests/${id}/approve/`, { method: "POST", body: note ? { note } : {} }),
  reject: (id: number, reason: string) =>
    api<RoleGrantRequest>(`/users/role-grant-requests/${id}/reject/`, { method: "POST", body: { reason } }),
  execute: (id: number) =>
    api<RoleGrantRequest>(`/users/role-grant-requests/${id}/execute/`, { method: "POST", body: {} }),
};
