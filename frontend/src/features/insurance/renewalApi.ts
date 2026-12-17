/** Insurance renewal management (3 Nov 2026): one renewal case per policy term, opened by the
 * server 30 days before expiry. Types and calls for /api/v1/insurance/renewal-cases/ and
 * /api/v1/insurance/renewals/{dashboard,kpis,assignees}/. Every figure is calculated by the
 * server; the screens never compute KPIs. The server is the security boundary. */
import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export type RenewalCaseStatus =
  | "PENDING" | "CONTACTED" | "QUOTATION_SENT" | "AWAITING_CLIENT"
  | "RENEWED" | "DECLINED" | "LOST" | "NOT_APPLICABLE" | "CANCELLED";
export type OpenCaseStatus = "PENDING" | "CONTACTED" | "QUOTATION_SENT" | "AWAITING_CLIENT";
export type ManualOutcome = "DECLINED" | "LOST" | "NOT_APPLICABLE";
export type ClientResponse = "INTERESTED" | "NOT_INTERESTED" | "NO_RESPONSE";
export type RenewalScope = "all" | "mine";
export type CaseStatusFilter = RenewalCaseStatus | "open" | "closed" | "overdue";

export interface RenewalEmployeeRef { id: number; full_name: string; is_active: boolean }

export interface RenewalTermRef {
  id: number;
  sequence: number;
  policy_number: string;
  premium_amount: string;
  premium_frequency: string;
  start_date: string;
  expiry_date: string;
}

export interface RenewalCase {
  id: number;
  policy: {
    id: number; client_id: number; client_name: string; company_id: number; company_name: string;
    insurance_type_id: number; insurance_type_display: string; status: string;
    responsible_employee: RenewalEmployeeRef | null;
  };
  term: RenewalTermRef;
  due_date: string;
  status: RenewalCaseStatus;
  status_label: string;
  is_open: boolean;
  is_overdue: boolean;
  overdue_at: string | null;
  days_to_expiry: number;
  assigned_to: RenewalEmployeeRef | null;
  client_response: ClientResponse | "";
  last_contact_at: string | null;
  quotation_amount: string | null;
  next_follow_up_on: string | null;
  remarks: string;
  closed_at: string | null;
  closed_by_name: string | null;
  close_reason: string;
  outcome_owner: RenewalEmployeeRef | null;
  renewed_on: string | null;
  renewal_term: RenewalTermRef | null;
  task_id: number | null;
  task_status: string | null;
  can_update: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface RenewalFollowUp {
  id: number;
  case_id: number;
  scheduled_on: string;
  notes: string;
  status: "SCHEDULED" | "COMPLETED" | "CANCELLED";
  is_missed: boolean;
  assigned_to: RenewalEmployeeRef | null;
  completed_on: string | null;
  outcome: string;
  closed_by_name: string | null;
  closed_at: string | null;
  created_by_name: string | null;
  created_at: string;
}

export interface RenewalCaseEvent {
  id: number;
  event_type: string;
  changes: Record<string, unknown>;
  actor_name: string | null;
  created_at: string;
}

export interface RenewalCaseDetail extends RenewalCase {
  follow_ups: RenewalFollowUp[];
  events: RenewalCaseEvent[];
}

export interface RenewalCaseFilters {
  scope?: RenewalScope;
  employee?: string;
  insurer?: number;
  insurance_type?: number;
  status?: CaseStatusFilter;
  due_from?: string;
  due_to?: string;
  cohort?: string;
  follow_up?: "today" | "missed";
  q?: string;
  page?: number;
}

export interface RenewalDashboard {
  as_of: string;
  scope: RenewalScope;
  month: string;
  is_manager: boolean;
  cards: {
    upcoming_renewals: number; my_renewals: number; follow_ups_due_today: number;
    follow_ups_missed: number; overdue_renewals: number; renewed_this_month: number;
    declined_lost_this_month: number; open_cases: number; unassigned_cases: number;
  };
  pipeline: { overdue: number; days_0_30: number; days_31_60: number; days_61_90: number };
  definitions: Record<string, string>;
}

export interface RenewalKpiRow {
  eligible: number; renewed: number; declined: number; lost: number; open: number; overdue: number;
  renewed_on_time: number; follow_ups_due: number; follow_ups_completed: number;
  follow_ups_missed: number; premium_due: string; premium_renewed: string;
  premium_renewed_new_terms: string;
  conversion_rate: number | null; on_time_rate: number | null;
  follow_up_completion_rate: number | null; premium_retention_rate: number | null;
}

export interface RenewalKpis {
  cohort: string;
  as_of: string;
  status: "provisional" | "final";
  provisional_reasons: string[];
  is_manager: boolean;
  excluded: number;
  terms_without_case: number;
  premium_frequency_mixed: boolean;
  total: RenewalKpiRow;
  employees: (RenewalKpiRow & { employee_id: number | null; employee_name: string | null })[];
}

export interface RenewalAssignee { id: number; full_name: string; department: string | null }

export interface ContactInput {
  version: number; client_response: ClientResponse; contacted_at?: string | null; note?: string;
  status?: OpenCaseStatus | null;
}
export interface CaseUpdateInput {
  version: number; status?: OpenCaseStatus; client_response?: ClientResponse | "";
  quotation_amount?: string | null; remarks?: string;
}

const base = "/insurance/renewal-cases/";

export const renewalCaseApi = {
  list: (filters: RenewalCaseFilters) =>
    api<Paginated<RenewalCase>>(base, { query: { ...filters } }),
  get: (id: number) => api<RenewalCaseDetail>(`${base}${id}/`),
  update: (id: number, input: CaseUpdateInput) =>
    api<RenewalCaseDetail>(`${base}${id}/`, { method: "PATCH", body: input }),
  contact: (id: number, input: ContactInput) =>
    api<RenewalCaseDetail>(`${base}${id}/contact/`, { method: "POST", body: input }),
  close: (id: number, version: number, outcome: ManualOutcome, reason: string) =>
    api<RenewalCaseDetail>(`${base}${id}/close/`, { method: "POST", body: { version, outcome, reason } }),
  reopen: (id: number, version: number, reason: string) =>
    api<RenewalCaseDetail>(`${base}${id}/reopen/`, { method: "POST", body: { version, reason } }),
  reassign: (id: number, version: number, employee: number, reason: string) =>
    api<RenewalCaseDetail>(`${base}${id}/reassign/`, { method: "POST", body: { version, employee, reason } }),
  scheduleFollowUp: (id: number, version: number, scheduled_on: string, notes: string) =>
    api<RenewalCaseDetail>(`${base}${id}/follow-ups/`, { method: "POST", body: { version, scheduled_on, notes } }),
  completeFollowUp: (id: number, outcome: string, completed_on?: string | null) =>
    api<RenewalCaseDetail>(`/insurance/renewal-follow-ups/${id}/complete/`, { method: "POST", body: { outcome, completed_on: completed_on || null } }),
  cancelFollowUp: (id: number, reason: string) =>
    api<RenewalCaseDetail>(`/insurance/renewal-follow-ups/${id}/cancel/`, { method: "POST", body: { reason } }),
};

export const renewalReportApi = {
  dashboard: (filters: Pick<RenewalCaseFilters, "scope" | "employee" | "insurer" | "insurance_type">) =>
    api<RenewalDashboard>("/insurance/renewals/dashboard/", { query: { ...filters } }),
  kpis: (filters: { cohort?: string; employee?: number; insurer?: number; insurance_type?: number }) =>
    api<RenewalKpis>("/insurance/renewals/kpis/", { query: { ...filters } }),
  assignees: () => api<RenewalAssignee[]>("/insurance/renewals/assignees/"),
  /** Insurance access conditions plus renewal_manager (Insurance Manager role). */
  access: () => api<{ granted: boolean; renewal_manager?: boolean }>("/insurance/access/"),
};

export const CASE_STATUS_LABEL: Record<RenewalCaseStatus, string> = {
  PENDING: "Pending",
  CONTACTED: "Contacted",
  QUOTATION_SENT: "Quotation sent",
  AWAITING_CLIENT: "Awaiting client",
  RENEWED: "Renewed",
  DECLINED: "Declined",
  LOST: "Lost",
  NOT_APPLICABLE: "Not applicable",
  CANCELLED: "Policy cancelled",
};

export const OPEN_STATUSES: OpenCaseStatus[] = ["PENDING", "CONTACTED", "QUOTATION_SENT", "AWAITING_CLIENT"];

/** Allowed moves between open statuses (mirrors renewal_services.TRANSITIONS; server decides). */
export const NEXT_STATUSES: Record<OpenCaseStatus, OpenCaseStatus[]> = {
  PENDING: ["CONTACTED", "QUOTATION_SENT", "AWAITING_CLIENT"],
  CONTACTED: ["QUOTATION_SENT", "AWAITING_CLIENT"],
  QUOTATION_SENT: ["CONTACTED", "AWAITING_CLIENT"],
  AWAITING_CLIENT: ["CONTACTED", "QUOTATION_SENT"],
};

export const CLIENT_RESPONSE_LABEL: Record<ClientResponse, string> = {
  INTERESTED: "Interested",
  NOT_INTERESTED: "Not interested",
  NO_RESPONSE: "No response",
};

export const CASE_EVENT_LABEL: Record<string, string> = {
  CREATED: "Case opened",
  TASK_CREATED: "Task created",
  ASSIGNED: "Assigned",
  REASSIGNED: "Reassigned",
  CONTACT_RECORDED: "Client contacted",
  QUOTATION_RECORDED: "Quotation recorded",
  STATUS_CHANGED: "Status changed",
  UPDATED: "Details updated",
  FOLLOW_UP_SCHEDULED: "Follow-up scheduled",
  FOLLOW_UP_COMPLETED: "Follow-up completed",
  FOLLOW_UP_CANCELLED: "Follow-up cancelled",
  OVERDUE_FLAGGED: "Flagged overdue",
  CLOSED: "Outcome recorded",
  RENEWED: "Renewed",
  TERM_CREATED: "New term created",
  CANCELLED: "Policy cancelled",
  REOPENED: "Reopened",
  BACKFILLED: "Recorded from earlier history",
};
