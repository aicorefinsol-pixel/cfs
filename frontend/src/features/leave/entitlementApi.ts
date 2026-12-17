/** Leave Management phase 2: employee entitlements. The backend decides everything (the policy
 * version, the amount, who may decide, what is current); these calls only send what the person
 * entered and show what the server answers. Nothing here has a default value, and an entitlement
 * that is not verified is worth zero paid days. */
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/apiClient";
import type { LeaveAuditEntry } from "./api";

type Body = Record<string, unknown>;
const P = "/leave/entitlements";

export type EntitlementKind = "ENTRY" | "CORRECTION" | "REVOCATION";
export type EntitlementStatus = "DRAFT" | "VERIFIED" | "REJECTED";
export type EntitlementLifecycle = "AWAITING_VERIFICATION" | "CURRENT" | "SUPERSEDED" | "REVOKED" | "REJECTED";
export type EntitlementMethod = "ANNUAL_UPFRONT" | "MONTHLY_ACCRUAL" | "MANUAL_VERIFIED";

export interface Entitlement {
  id: number; employee: number; employee_name: string; employee_code: string | null;
  leave_type: number; leave_type_code: string; leave_type_name: string;
  year_start: string; year_end: string; effective_from: string; joining_date: string;
  kind: EntitlementKind; supersedes: number | null; method: EntitlementMethod;
  days: string; reason: string; evidence: string;
  policy_version: number; policy_version_number: number; policy_digest: string; facts_digest: string;
  status: EntitlementStatus; lifecycle: EntitlementLifecycle; is_current: boolean; effective_days: string;
  created_by_name: string | null; editor_names: string[]; created_at: string; updated_at: string;
  decided_by_name: string | null; decided_at: string | null; decision_note: string;
  you_prepared_or_edited: boolean; you_are_the_employee: boolean; warnings: string[];
}

export interface EntitlementPreview {
  employee: number; employee_name: string; leave_type: string; year_start: string; year_end: string;
  joining_date: string; earliest_effective_from: string; effective_from: string;
  method: EntitlementMethod; derived_days: string | null; days_entered_by_hr: boolean;
  reason_and_evidence_required: boolean; policy_version: number; policy_digest: string;
  warnings: string[]; current_entitlement: number | null; draft_entitlement: number | null;
}

export interface EntitlementEmployee {
  id: number; full_name: string; employee_code: string | null; department: string;
  date_of_joining: string | null; blocked_reason: string; is_you: boolean;
}

export interface MyEntitlementItem {
  credited: string; reserved: string; consumed: string; available: string;
  leave_type: string; leave_type_name: string; verified: boolean; method: string; days: string;
  effective_from: string | null; policy_version: number | null;
  months_counted: number | null; accrued_to_date: string | null;
}

export interface MyEntitlement {
  employee: { id: number; full_name: string } | null; as_of: string;
  leave_year: { state: string; message: string; start: string | null; end: string | null } | null;
  entitlements: MyEntitlementItem[];
}

export const entitlementKeys = {
  list: (filters: object) => ["leave", "entitlements", "list", filters] as const,
  preview: (query: object) => ["leave", "entitlements", "preview", query] as const,
  employees: (q: string) => ["leave", "entitlements", "employees", q] as const,
  history: (id: number) => ["leave", "entitlements", "history", id] as const,
  mine: ["leave", "entitlements", "mine"] as const,
};

export const entitlementApi = {
  list: (query: Record<string, string | undefined>) => api<Entitlement[]>(`${P}/`, { query }),
  create: (body: Body) => api<Entitlement>(`${P}/`, { method: "POST", body }),
  update: (id: number, body: Body) => api<Entitlement>(`${P}/${id}/`, { method: "PATCH", body }),
  discard: (id: number, reason: string) => api<void>(`${P}/${id}/`, { method: "DELETE", body: { reason } }),
  verify: (id: number, digest: string, note: string) => api<Entitlement>(`${P}/${id}/verify/`, { method: "POST", body: { digest, note } }),
  reject: (id: number, reason: string, digest: string) => api<Entitlement>(`${P}/${id}/reject/`, { method: "POST", body: { reason, digest } }),
  correct: (id: number, body: Body) => api<Entitlement>(`${P}/${id}/correct/`, { method: "POST", body }),
  revoke: (id: number, reason: string, evidence: string) => api<Entitlement>(`${P}/${id}/revoke/`, { method: "POST", body: { reason, evidence } }),
  history: (id: number) => api<LeaveAuditEntry[]>(`${P}/${id}/history/`),
  preview: (query: Record<string, string | undefined>) => api<EntitlementPreview>(`${P}/preview/`, { query }),
  employees: (q: string) => api<EntitlementEmployee[]>(`${P}/employees/`, { query: { q } }),
  mine: () => api<MyEntitlement>(`${P}/mine/`),
};

export const useEntitlements = (filters: Record<string, string | undefined>) =>
  useQuery({ queryKey: entitlementKeys.list(filters), queryFn: () => entitlementApi.list(filters) });

export function useEntitlementPreview(query: Record<string, string | undefined>, enabled: boolean) {
  return useQuery({ queryKey: entitlementKeys.preview(query), queryFn: () => entitlementApi.preview(query), enabled, retry: false });
}

export const useEntitlementEmployees = (q: string, enabled: boolean) =>
  useQuery({ queryKey: entitlementKeys.employees(q), queryFn: () => entitlementApi.employees(q), enabled });

export const useEntitlementHistory = (id: number | null) =>
  useQuery({ queryKey: entitlementKeys.history(id ?? 0), queryFn: () => entitlementApi.history(id as number), enabled: id !== null });

export const useMyEntitlement = () => useQuery({ queryKey: entitlementKeys.mine, queryFn: entitlementApi.mine });

export const METHOD_LABEL: Record<string, string> = {
  ANNUAL_UPFRONT: "Annual credit up front (from the policy)",
  MONTHLY_ACCRUAL: "Monthly accrual (from the policy)",
  MANUAL_VERIFIED: "Manual, entered by HR",
};

export const LIFECYCLE_LABEL: Record<EntitlementLifecycle, string> = {
  AWAITING_VERIFICATION: "Awaiting verification", CURRENT: "Current", SUPERSEDED: "Superseded",
  REVOKED: "Revoked", REJECTED: "Rejected",
};

export const KIND_LABEL: Record<EntitlementKind, string> = { ENTRY: "Entitlement", CORRECTION: "Correction", REVOCATION: "Revocation" };

const ACTION_LABEL: Record<string, string> = {
  "leave.entitlement_entered": "Entered", "leave.entitlement_updated": "Draft edited",
  "leave.entitlement_discarded": "Draft discarded", "leave.entitlement_verified": "Verified",
  "leave.entitlement_rejected": "Rejected", "leave.entitlement_correction_entered": "Correction entered",
  "leave.entitlement_revocation_entered": "Revocation entered", "leave.entitlement_refused": "Refused",
};
export const entitlementActionLabel = (action: string) => ACTION_LABEL[action] ?? action.replace(/[._]/g, " ");
