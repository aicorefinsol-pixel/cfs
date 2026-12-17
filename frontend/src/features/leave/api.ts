/** Leave Management phase 1 (policy foundation): leave types, policy versions and leave-year
 * versions. The backend decides everything (validation, overlap, activation, locking); these calls
 * only send what the person entered and show what the server answers. Nothing here has a default
 * value: a value that was never configured is sent as nothing and shown as "Not configured". */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError } from "../../api/apiClient";

type Body = Record<string, unknown>;
const P = "/leave";

export type VersionStatus = "DRAFT" | "ACTIVE" | "RETIRED";
export type Consumption = "CHARGED" | "NOT_CHARGED" | "";
export type EntitlementMethod = "ANNUAL_UPFRONT" | "MONTHLY_ACCRUAL" | "MANUAL_VERIFIED" | "";
export type LapseRule = "LAPSE_UNUSED_AT_YEAR_END" | "LAPSE_CARRIED_AFTER_EXPIRY" | "NO_LAPSE" | "";

export interface LeaveType {
  id: number; code: string; name: string; generates_balance: boolean; is_active: boolean; sort_order: number;
}

interface VersionBase {
  id: number; version: number; status: VersionStatus;
  effective_from: string | null; effective_to: string | null; note: string;
  missing_for_activation?: Record<string, string>;
  created_by_name?: string | null; created_at?: string | null;
  /** Policy drafts: everyone who prepared or edited it, and whether the signed-in user did. */
  editor_names?: string[]; you_prepared_or_edited?: boolean;
  activated_by_name?: string | null; activated_at?: string | null; activation_reason?: string;
  params_digest?: string;
  ended_by_name?: string | null; ended_at?: string | null;
  retired_by_name?: string | null; retired_at?: string | null; retirement_reason?: string;
}

export interface LeavePolicy extends VersionBase {
  leave_type: number; leave_type_code: string;
  weekly_off_consumption: Consumption; public_holiday_consumption: Consumption;
  non_working_saturday_consumption: Consumption; special_working_day_consumption: Consumption;
  notice_days: number | null; emergency_window_days: number | null;
  entitlement_method: EntitlementMethod;
  annual_credit_days: string | null; monthly_accrual_days: string | null;
  carry_forward_allowed: boolean | null; carry_forward_limit_days: string | null;
  carry_forward_expiry_months: number | null; lapse_rule: LapseRule;
}

export interface LeaveYear extends VersionBase {
  year_start_month: number | null; year_start_day: number | null;
  year_end_month: number | null; year_end_day: number | null;
  current_problems?: Record<string, string>;
}

export interface LeaveAuditEntry {
  id: number; action: string; actor: string | null; occurred_at: string;
  old_value: unknown; new_value: unknown;
}

export interface ResolveResult<T> {
  state: "CONFIGURED" | "UNCONFIGURED" | "CONFLICT"; message: string; version: T | null;
}

export type Kind = "policies" | "years";

export const leaveKeys = {
  all: ["leave"] as const,
  types: ["leave", "types"] as const,
  policies: ["leave", "policies"] as const,
  years: ["leave", "years"] as const,
  history: (kind: Kind, id: number) => ["leave", "history", kind, id] as const,
  resolve: (kind: Kind, type: string, date: string) => ["leave", "resolve", kind, type, date] as const,
};

export const leaveApi = {
  types: () => api<LeaveType[]>(`${P}/types/`),
  list: <T>(kind: Kind) => api<T[]>(`${P}/${kind}/`),
  create: <T>(kind: Kind, body: Body) => api<T>(`${P}/${kind}/`, { method: "POST", body }),
  update: <T>(kind: Kind, id: number, body: Body) => api<T>(`${P}/${kind}/${id}/`, { method: "PATCH", body }),
  discard: (kind: Kind, id: number, reason: string) =>
    api<void>(`${P}/${kind}/${id}/`, { method: "DELETE", body: { reason } }),
  activate: <T>(kind: Kind, id: number, reason: string) =>
    api<T>(`${P}/${kind}/${id}/activate/`, { method: "POST", body: { reason } }),
  endDate: <T>(kind: Kind, id: number, effective_to: string, reason: string) =>
    api<T>(`${P}/${kind}/${id}/end-date/`, { method: "POST", body: { effective_to, reason } }),
  retire: <T>(kind: Kind, id: number, reason: string) =>
    api<T>(`${P}/${kind}/${id}/retire/`, { method: "POST", body: { reason } }),
  history: (kind: Kind, id: number) => api<LeaveAuditEntry[]>(`${P}/${kind}/${id}/history/`),
  resolve: <T>(kind: Kind, date: string, leaveType?: string) =>
    api<ResolveResult<T>>(`${P}/${kind}/resolve/`, { query: { leave_type: leaveType, date } }),
};

export const useLeaveTypes = () => useQuery({ queryKey: leaveKeys.types, queryFn: leaveApi.types });
export const usePolicies = () => useQuery({ queryKey: leaveKeys.policies, queryFn: () => leaveApi.list<LeavePolicy>("policies") });
export const useLeaveYears = () => useQuery({ queryKey: leaveKeys.years, queryFn: () => leaveApi.list<LeaveYear>("years") });

export function useHistory(kind: Kind, id: number | null) {
  return useQuery({ queryKey: leaveKeys.history(kind, id ?? 0), queryFn: () => leaveApi.history(kind, id as number), enabled: id !== null });
}

/** `date` empty = nothing asked yet (nothing fetched). A 4xx is final: no retries. */
export function useResolve<T>(kind: Kind, date: string, leaveType?: string) {
  return useQuery({
    queryKey: leaveKeys.resolve(kind, leaveType ?? "", date),
    queryFn: () => leaveApi.resolve<T>(kind, date, leaveType),
    enabled: date !== "",
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 3,
  });
}

/** Any leave configuration write: afterwards everything leave-related is reloaded from the server
 * (lists, histories, resolve previews). A failed write also reloads, because someone else may have
 * changed the version meanwhile. No success is shown unless the server answered 2xx. */
export function useLeaveMutation<TArgs, TResult>(fn: (args: TArgs) => Promise<TResult>, onDone?: (result: TResult) => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: async (result) => {
      onDone?.(result);
      await qc.invalidateQueries({ queryKey: leaveKeys.all });
    },
    onError: () => qc.invalidateQueries({ queryKey: leaveKeys.all }),
  });
}

export function fieldError(error: unknown, field: string): string | undefined {
  return error instanceof ApiError ? error.fields?.[field]?.join(" ") : undefined;
}

/** Field problems of an error, one line each, skipping the fields shown next to their own input. */
export function problemLines(error: unknown, skip: string[] = []): string[] {
  if (!(error instanceof ApiError)) return [];
  return Object.entries(error.fields ?? {})
    .filter(([field]) => !skip.includes(field))
    .flatMap(([, messages]) => (Array.isArray(messages) ? messages : [String(messages)]));
}
