/** Unified Lead Management (7 Dec 2026): ONE canonical lead (the sourcing prospect) seen as "Sent by
 * me" and "Received", with product workflows (Insurance, RM-first SIP/Lumpsum -> Operations
 * requests, Loan P4). Every number, state and permission comes from the server; the browser only
 * ticks a display countdown from the server's `seconds_remaining` and never decides overdue. */
import { api, apiUpload } from "../../api/apiClient";

export interface EmpRef { id: number; full_name: string }
export type LeadView = "sent" | "received" | "all";

export interface LeadRow {
  id: number; lead_no: string; name: string; product: string; workflow: string; stage: string; stage_label: string;
  status: string; source_employee: EmpRef | null; created_by_name?: string | null; assigned_rm: EmpRef | null; processing_employee: EmpRef | null;
  parent_lead_no: string | null; expected_value: string | null; current_clock: SlaClock | null; overdue: boolean;
  created_at: string; actual_amount: string | null; converted: boolean; payment_status: string | null;
  existing_client_id: number | null; origin: string;
}
export interface RmOption { id: number; full_name: string; department: string }
export interface BusinessTransactionRef { id: number; status: string; amount: string; date: string; reference: string; product: string }

export interface SlaClock {
  id: number; stage: string; label: string; cycle: number; started_at: string; due_at: string; completed_at: string | null;
  clock: "WORKING" | "WALL" | "WORKDAYS" | "SAMEDAY"; hours: number | null; working_days: number | null;
  state: "RUNNING" | "OVERDUE" | "DONE" | "DONE_LATE" | "STOPPED" | "STOPPED_OVERDUE"; seconds_remaining: number; overdue_seconds: number;
  server_now: string; employee: EmpRef | null; responsible: EmpRef | null; completed_by: string | null;
  overdue_flagged_at: string | null; reason: { text: string; submitted_at: string } | null; reason_required: boolean;
  stopped_at?: string | null; stop_reason?: string;
  review?: { id: number; status: ReviewStatus; reviewed_at: string | null; admin_comment: string } | null;
}
export type ReviewStatus = "PENDING_REVIEW" | "ACCEPTED" | "REJECTED" | "CLARIFICATION_REQUIRED";

export interface Quotation {
  id: number; version_no: number; insurer: string; insurance_type: string; premium: string; details: string;
  evidence_ref: string; revision_reason: string; prepared_at: string; prepared_by: string;
  /** The mandatory quotation file; null only for quotations made before the file became mandatory. */
  attachment?: { id: number; filename: string; size_bytes: number; sha256: string; uploaded_at: string } | null;
  decision: "PENDING" | "ACCEPTED" | "REVISE" | "DECLINED"; decided_at: string | null; decision_note: string;
}
export interface Payment {
  status: string; channel: string; link_ref: string; link_sent_at: string | null; payment_ref: string;
  amount: string | null; confirmed_at: string | null; quotation_id: number | null;
  events: { old: string; new: string; note: string; at: string }[];
}
export interface Proposal {
  id: number; product: string; response: string; proposed_at: string; proposed_by: string; notes: string;
  responded_at: string | null; interest_level: string; objection: string; next_followup_at: string | null;
  expected_amount: string | null; request: { id: number; lead_no: string; status: string; stage: string } | null;
}
export interface LoanLogRow {
  id: number; kind: string; label: string; occurred_at: string; recorded_at: string; actor: string; channel: string;
  recipient: string; checklist_ref: string; outstanding: string[]; received: string[]; remarks: string;
  log_ref: string; refs: string[];
}
export interface LoanCaseView {
  case_id: number; version: number; referring_rm: EmpRef | null; loan_need: string; documents_held: string[];
  checklist: string[]; checklist_ref: string; outstanding: string[]; checklist_sent_at: string | null;
  last_client_response_at: string | null; silence_since: string | null; rm_informed_at: string | null;
  file_complete_at: string | null; p6_started_at: string | null; p6_stage: string | null; bucket: string;
  references: Record<string, { step: string; kpi: string | null; controls: string[] }>; review_refs: string[];
  abilities: { send_checklist: boolean; record_chase: boolean; inform_rm: boolean; rm_record_documents: boolean; confirm_complete: boolean };
  log: LoanLogRow[];
}
export type JourneyLevel = "ON_TRACK" | "OVERDUE";
/** waiting = the client asked for a call back; available = can be done but is not the main action; not_triggered = only if the
 * condition happens (Loan P4.4/P4.5); not_applicable / skipped = decided by the server from the real state. */
export type JourneyStepState = "done" | "current" | "locked" | "stopped" | "waiting" | "available" | "not_applicable" | "not_triggered" | "skipped";
export interface JourneyStep {
  key: string; title: string; instruction: string; action: string | null;
  department: { code: string; name: string }; state: JourneyStepState;
  /** Visual milestone only (Contact, Documents). The step keeps its own key, action, SLA and permissions. */
  group?: { key: string; label: string } | null;
  responsible: EmpRef | null; queue: boolean; sla_stage: string | null; sla_defined: boolean;
  sla: SlaClock | null; level: JourneyLevel | null; can_act: boolean;
}
/** Built by the server from the real SLA rows and abilities (apps/sourcing/journey.py). Nothing here is a deadline. */
export interface Journey {
  kind: "insurance" | "rm_first" | "operations" | "loan" | "standard"; stage: { code: string; label: string }; steps: JourneyStep[]; current: string | null;
  next: { title: string; department: { code: string; name: string }; responsible: EmpRef | null } | null;
  finished: boolean; closed: boolean;
}

export interface LeadBlock {
  lead_no: string; workflow: "STANDARD" | "INS_V2" | "RM_FIRST" | "OPS_REQUEST"; origin: string;
  assigned_rm: EmpRef | null; existing_client: { id: number; name: string; code: string } | null;
  parent: { id: number; lead_no: string } | null;
  requests: { id: number; lead_no: string; product: string; stage: string; stage_label: string; status: string; processing_employee: EmpRef | null }[];
  slas: SlaClock[];
  abilities: Record<string, boolean>;
  work_credits: { employee: EmpRef; role: string; kind: string; sla_met: boolean | null; at: string }[];
  role_of_viewer: "admin" | "source" | "rm" | "processor" | "viewer";
  journey?: Journey | null;
  quotations?: Quotation[]; payment?: Payment | null; proposals?: Proposal[]; loan?: LoanCaseView | null;
  /** RM-first: Goal Planning + the product the RM selected on the Purpose / Product stage. */
  purpose_product?: PurposeProduct;
  /** Operations request: KYC status (before Document Collection) and the document requests sent to the RM. */
  kyc_status?: "YES" | "NO" | null;
  rm_document_requests?: RmDocumentRequestView[];
}
export interface PurposeProduct {
  goal_planning: boolean; goal_planning_at: string | null; goal_planning_note: string; selected_product: string | null; options: string[];
}
export interface RmDocumentRequestView {
  id: number; status: "ACTIVE" | "CLOSED"; task_id: number; task_reference: string; task_status: string; completed: boolean;
  rm: { id: number; full_name: string }; requested_by: string; requested_at: string; required_documents: string;
  files: { id: number; filename: string; size_bytes: number; uploaded_at: string; uploaded_by: string }[];
}

export interface ContributionProduct {
  product: string; code: string; unit: "amount" | "count"; target: string | null; min_average_ticket: string | null;
  achieved: string; achieved_amount: string; converted: number; pending_count: number; pending_value: string;
  remaining: string | null; pct: string | null; failed: number; in_qualification: number;
}
export interface Contribution {
  quarter_start: string; quarter_end: string; quarter_label?: string; scope?: "all" | "self"; products: ContributionProduct[];
  employees: { employee: EmpRef; by_product: Record<string, { amount: string; converted: number }> }[];
  departments: { department: string; converted: number; amount: string }[];
  work_credits?: { employee: EmpRef; role: string; done: number; on_time: number; late: number }[]; note?: string;
}
export interface OverdueRow extends SlaClock {
  lead_id: number; lead_no: string; lead_name: string; product: string; review_status: ReviewStatus | "NO_REASON";
}
export interface OverdueTrailEntry { kind: string; status_after: string; comment: string; by: string; at: string }
export interface OverdueCase extends OverdueRow {
  source: string; department: string; assigned_employee: string | null; reviewed_by: string | null; reviewed_at: string | null;
  admin_comment: string; trail: OverdueTrailEntry[];
}

export interface LoanPipelineCase {
  id: number; lead_no: string; name: string; stage: string; stage_label: string; bucket: string;
  loan_manager: EmpRef | null; referring_rm: EmpRef | null; source: EmpRef; outstanding: number; file_complete: boolean;
  past_standard: boolean; overdue_stages: { stage: string; label: string; overdue_seconds: number; responsible: EmpRef | null }[];
}
export interface LoanPipeline { server_now: string; refs: string[]; total: number; counts: Record<string, number>; buckets: Record<string, LoanPipelineCase[]> }
export interface LoanDayEnd { server_now: string; refs: string[]; count: number; cases: LoanPipelineCase[] }
export interface LoanRmFlags { server_now: string; flags: { lead_no: string; prospect: number; name: string; state: string; due_at: string; completed_at: string | null; overdue_seconds: number; rm: EmpRef }[] }

export interface RenewalCalendarCase { id: number; policy: { policy_number?: string; client_name?: string; [k: string]: unknown }; due_date: string; status: string; status_label: string; assigned_to: EmpRef | null; overdue_at: string | null }
export interface RenewalCalendar {
  month: string; label: string; previous: string; next: string; first_weekday: number; days_in_month: number; today: string;
  summary: Record<"total" | "open" | "renewed" | "declined" | "lost" | "overdue", number>;
  days: { date: string; total: number; open: number; renewed: number; declined: number; lost: number; overdue: number; cases: RenewalCalendarCase[] }[];
}

const LM = "/lead-management";
const post = <T,>(path: string, body: object) => api<T>(path, { method: "POST", body });

export const leadHubApi = {
  rmOptions: () => api<RmOption[]>(`${LM}/rm-options/`),
  clientMatch: (mobile: string) =>
    api<{ match: { id: number; name: string; rm: { id: number; full_name: string } | null } | null }>(`${LM}/client-match/?mobile=${encodeURIComponent(mobile)}`),
  byInsuranceProspect: (id: number) => api<{ id: number; lead_no: string }>(`${LM}/by-insurance-prospect/${id}/`),
  list: (view: LeadView, params: Record<string, string> = {}) => {
    const q = new URLSearchParams({ view, ...params }).toString();
    return api<{ results: LeadRow[]; count?: number }>(`${LM}/?${q}`);
  },
  workspace: (id: number) => api<{ id: number; version: number; lead: LeadBlock; business_transactions: BusinessTransactionRef[]; insurance_record: { prospect_id: number } | null; credit: { state: string; amount: string } | null; info: { stage: string; status: string; name: string } }>(`/sourcing/prospects/${id}/workspace/`),
  action: (id: number, path: string, body: object) => post<unknown>(`${LM}/${id}/${path}/`, body),
  /** Multipart action (a mandatory file). Same CSRF handling and error shape as every other call. */
  actionUpload: (id: number, path: string, form: FormData) => apiUpload<unknown>(`${LM}/${id}/${path}/`, form),
  rmDocumentFileUrl: (leadId: number, attachmentId: number) => `/api/v1${LM}/${leadId}/ops/rm-documents/${attachmentId}/download/`,
  quotationFileUrl: (leadId: number, quotationId: number) => `/api/v1${LM}/${leadId}/quotations/${quotationId}/attachment/`,
  overdueReason: (slaId: number, reason: string) => post<unknown>(`${LM}/sla/${slaId}/reason/`, { reason }),
  overdueCase: (slaId: number) => api<OverdueCase>(`${LM}/sla/${slaId}/case/`),
  reviewOverdue: (slaId: number, decision: "ACCEPT" | "REJECT" | "REQUEST_CLARIFICATION", comment: string) =>
    post<unknown>(`${LM}/sla/${slaId}/review/`, { decision, comment }),
  respondOverdue: (slaId: number, response: string) => post<unknown>(`${LM}/sla/${slaId}/respond/`, { response }),
  overdue: (missingReason: boolean) => api<{ results: OverdueRow[] }>(`${LM}/overdue/${missingReason ? "?missing_reason=1" : ""}`),
  contribution: (employee?: string) => api<Contribution>(`${LM}/contribution/${employee ? `?employee=${employee}` : ""}`),
  loanPipeline: (view: "pipeline" | "day_end" | "rm_flags") => api<LoanPipeline | LoanDayEnd | LoanRmFlags>(`${LM}/loan/pipeline/?view=${view}`),
  recordReview: (body: { held_at: string; attendees: string[]; summary: string; lines: { prospect: number; comment: string; next_action: string; next_owner?: number | null; next_due?: string | null }[] }) =>
    post<{ id: number; scheduled_for: string; lines: number }>(`${LM}/loan/reviews/`, body),
  renewalCalendar: (month: string, params: Record<string, string> = {}) => {
    const q = new URLSearchParams({ month, ...params }).toString();
    return api<RenewalCalendar>(`/insurance/renewals/calendar/?${q}`);
  },
};

export function fmtRemaining(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  return `${m}m ${String(r).padStart(2, "0")}s`;
}
export const inr = (v: string | null | undefined) => (v == null ? "—" : `₹${Number(v).toLocaleString("en-IN")}`);
