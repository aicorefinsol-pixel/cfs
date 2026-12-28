/** Employee Activity (CFS Monitor, Admin only). Read-only contract: backend
 * apps/crm/api/activity_serializers.py. The backend counts everything; React only shows it. */
import { api, ApiError } from "../../../api/apiClient";
import type { MonitoredEmployee, Paginated } from "../../../api/types";

/** value null = no target is available. It is shown as a dash, never as zero. */
export interface ActivityTarget { value: number | null; state: string; }
/** COMPLETED is recorded as done. COMPLETED_INFERRED is not: only a later contact is recorded. */
export type FollowUpState = "OVERDUE" | "DUE_TODAY" | "UPCOMING" | "COMPLETED" | "COMPLETED_INFERRED" | "RESCHEDULED" | "CANCELLED";
export type FollowUpScope = "DUE_IN_RANGE" | "OPEN_NOW";
export type Party = "LEAD" | "CLIENT";

export interface ActivitySummary {
  calls: { total: number; lead: number; client: number; target: ActivityTarget };
  meetings: { completed: number; recorded: number; target: ActivityTarget };
  follow_ups: {
    due: number; overdue: number; due_today: number; upcoming: number; completed: number; completed_inferred: number; rescheduled: number; cancelled: number;
    overdue_now: number; due_today_now: number; upcoming_now: number;
  };
  responsibilities: { completed: number; expected: number | null };
  pipeline: { open: number; converted: number; closed: number };
  portfolio: { clients: number; reviews: number; reviews_completed: number; by_status: Record<string, number> };
}
export interface ActivityOverviewRow { employee: MonitoredEmployee; summary: ActivitySummary; }
interface Range { date_from: string; date_to: string; server_time: string; timezone: string; }
export interface ActivityOverview extends Range { employees: ActivityOverviewRow[]; }
export interface ActivityDay {
  date: string; calls: number; lead_calls: number; client_calls: number; calls_target: ActivityTarget;
  meetings: number; meetings_target: ActivityTarget; follow_ups_due: number; follow_ups_completed: number; follow_ups_completed_inferred: number; follow_ups_overdue: number;
  responsibilities_completed: number; responsibilities_expected: number | null; reviews_completed: number;
}
/** Figures at the top of each tab: over every row of the tab, not one page of it. */
export interface ActivityInsights {
  calls: { people: number; with_follow_up: number; by_outcome: { code: string; label: string; count: number }[] };
  meetings: { people: number; held: number; scheduled: number; not_held: number; cancelled: number };
  pipeline: { overdue: number; no_follow_up: number; by_stage: { label: string; count: number }[] };
  portfolio: { overdue: number; due: number; in_progress: number; submitted: number };
}
export interface EmployeeActivityDetail extends Range { employee: MonitoredEmployee; summary: ActivitySummary; insights: ActivityInsights; daily: ActivityDay[]; }

interface PartyRow { source: string; id: number; party: Party; party_id: number; party_ref: string; party_name: string; }
export interface CallRow extends PartyRow {
  employee_name: string; at: string; logged_at: string; outcome: string; outcome_code: string; notes: string;
  next_followup_at: string | null; followup_status: FollowUpState | ""; counted: boolean;
}
export interface MeetingRow extends PartyRow {
  at: string; kind: string; mode: string; status: "HELD" | "SCHEDULED" | "NOT_HELD" | "CANCELLED"; purpose: string; outcome: string; cancel_reason: string; notes: string;
  next_followup_at: string | null; followup_status: FollowUpState | ""; counted: boolean;
}
export interface FollowUpRow extends PartyRow {
  set_at: string; due_at: string; status: FollowUpState; completed_at: string | null; later_contact_at: string | null; reason: string; notes: string;
}
export interface PipelineRow {
  kind: "LEAD" | "CLIENT_OPPORTUNITY" | "BUSINESS_LEAD"; id: number; ref: string; name: string; stage: string; result: "OPEN" | "CONVERTED" | "CLOSED";
  assigned_at: string | null; closed_on: string | null; last_outcome: string; last_note: string; last_contact_at: string | null; next_followup_at: string | null;
}
export interface ClientRow {
  id: number; client_code: string; name: string; is_active: boolean; kyc_status: string;
  last_approved_review_date: string | null; review_due_on: string | null; review_state: string; open_review: number | null;
}
export interface ReviewRow {
  id: number; client_id: number; client_code: string; client_name: string; review_date: string; status: string; status_label: string;
  submitted_at: string | null; decided_at: string | null; completed: boolean;
}

export interface ActivityFilters { date_from?: string; date_to?: string; department?: string; employee?: string; party?: string; status?: string; scope?: string; state?: string; page?: number; }
const BASE = "/operations/employee-activity/";
export const activityKey = (...parts: unknown[]) => ["employee-activity", ...parts];

export const employeeActivityApi = {
  overview: (filters: ActivityFilters) => api<ActivityOverview>(BASE, { query: { ...filters } }),
  detail: (id: number, filters: ActivityFilters) => api<EmployeeActivityDetail>(`${BASE}${id}/`, { query: { ...filters } }),
  rows: <T>(id: number, tab: string, filters: ActivityFilters) => api<Paginated<T>>(`${BASE}${id}/${tab}/`, { query: { ...filters } }),
};

// --- every department ----------------------------------------------------------------------------
// Contract: backend apps/employee_activity/api/serializers.py. A table's cells follow the columns
// that come with it, so a department's table is described once, in the backend.

export type StaffRole = "RM" | "HR" | "LOAN" | "INSURANCE" | "MARKETING" | "OPERATIONS" | "GENERAL";
export type RecordState = "OVERDUE" | "OPEN" | "DONE" | "CLOSED" | "INFO";
export type KpiTone = "neutral" | "warning" | "error";
export interface DutyCounts { expected: number; completed: number; pending: number; overdue: number; completed_late: number; }
export interface StaffRow {
  employee: MonitoredEmployee; role: StaffRole; role_label: string; first_login_at: string | null; duties: DutyCounts;
  headline: { label: string; value: number; target: number | null; tone: KpiTone }[]; pending: { open: number; overdue: number };
}
export interface StaffOverview extends Range { employees: StaffRow[]; }
export interface StaffKpi { key: string; label: string; value: number; now: boolean; tone: KpiTone; tab: string; view: string; }
export interface StaffTab { key: string; label: string; views: { key: string; label: string; empty: string; note: string; state_labels: Partial<Record<RecordState, string>> }[]; }
export interface StaffDay { date: string; first_login_at: string | null; duties_completed: number; duties_expected: number; actions: Record<string, number>; }
export interface FileLink { name: string; url: string; by: string; }
export type CellValue = string | number | boolean | FileLink[] | null;
export interface StaffRecord { id: string; state: RecordState; cells: Record<string, CellValue>; }
export interface StaffColumn { key: string; label: string; type: string; }
export interface StaffRecords extends Paginated<StaffRecord> { columns: StaffColumn[]; states: Partial<Record<RecordState, number>>; }
export interface StaffDetail extends Range {
  employee: MonitoredEmployee; role: StaffRole; role_label: string; designation: string; duties: DutyCounts; pending: { open: number; overdue: number };
  kpis: StaffKpi[]; tabs: StaffTab[]; daily: StaffDay[]; attention: StaffRecord[]; data_notes: string[];
}
export interface KraLine {
  code: string; name: string; weight: number; unit: string; lower_is_better: boolean; basis: string; measured_by: string; target: number | null; target_to_date: number | null;
  target_source: "PLAN" | "OVERRIDE" | null; override_from: string | null; override_to: string | null; actual: number | null; achievement_pct: number | null;
  official_points: number | null; reason: string;
}
export interface StaffKra {
  month: string; cutoff: string | null; cutoff_date: string | null; plan: string | null; plan_reason: string; provisional: boolean; lines: KraLine[];
  official: { status: string; final_total: number | null; maximum: number | null; band: string; cutoff_date: string | null } | null;
}

const ALL = `${BASE}all/`;
export const staffApi = {
  overview: (filters: ActivityFilters) => api<StaffOverview>(ALL, { query: { ...filters } }),
  detail: (id: number, filters: ActivityFilters) => api<StaffDetail>(`${ALL}${id}/`, { query: { ...filters } }),
  kra: (id: number, filters: ActivityFilters) => api<StaffKra>(`${ALL}${id}/kra/`, { query: { ...filters } }),
  records: (id: number, tab: string, view: string, filters: ActivityFilters) => api<StaffRecords>(`${ALL}${id}/records/${tab}/${view}/`, { query: { ...filters } }),
};

/** Same download pattern as the overdue report: the current filters, every row, no paging. */
export async function downloadEmployeeActivity(id: number, filters: ActivityFilters): Promise<string> {
  const url = new URL(`/api/v1${ALL}${id}/export/excel/`, window.location.origin);
  for (const [key, value] of Object.entries(filters)) {
    if (key !== "page" && value !== undefined && value !== "") url.searchParams.set(key, String(value));
  }
  const response = await fetch(url, { credentials: "include" });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, data?.code ?? "error", data?.message ?? "The export could not be created.", data?.fields ?? {});
  }
  const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "")?.[1] ?? "employee-activity.xlsx";
  const href = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(href);
  return name;
}
