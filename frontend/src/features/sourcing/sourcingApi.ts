/** Company-wide business sourcing (Insurance, Loan, SIP, Lumpsum). Credit is granted by the server only on a
 * verified completion event; nothing here can mark a case completed. */
import { api } from "../../api/apiClient";
import type { Paginated } from "../../api/types";

export type SourcingProduct = "INSURANCE" | "LOAN" | "SIP" | "LUMPSUM";
export type SourcingStatus = "SUBMITTED" | "ASSIGNED" | "IN_PROGRESS" | "COMPLETED" | "CANCELLED" | "FAILED" | "NOT_INTERESTED";
/** Same contract as the backend `_emp()`: {id, full_name}. */
export interface EmpRef { id: number; full_name: string }
export type TransactionStatus = "SUBMITTED" | "VERIFIED" | "REJECTED" | "REVERSED";
export interface LinkedTransaction {
  id: number; status: TransactionStatus; status_label: string; amount: string; annualized_amount: string;
  transaction_date: string; client_name: string; client_code: string; external_ref: string;
  verified_at: string | null; reversed_at: string | null;
}
export interface Stage { source: "insurance" | "crm" | "sourcing"; code: string; label: string }
export interface TransactionCandidate {
  id: number; client_name: string; client_code: string; rm_name: string; product_category_name: string;
  kpi_bucket: string; transaction_date: string; amount: string; annualized_amount: string;
  external_ref: string; status: TransactionStatus; status_label: string;
}
export interface InsuranceTypeOption { id: number; code: string; label: string; requires_details: boolean }

export interface SourcedProspect {
  id: number; product: SourcingProduct; name: string; organization_name: string; mobile: string; details: string;
  estimated_value: string | null; status: SourcingStatus; status_label: string;
  source_employee: EmpRef | null; processing_employee: EmpRef | null;
  processing_department: { id: number; code: string; name: string };
  insurance_prospect: number | null; transaction: number | null; client_owner?: EmpRef | null;
  stage_code?: string; stage_label?: string;
  linked_transaction: LinkedTransaction | null; stage: Stage; closed_at: string | null; close_reason: string;
  credit: { state: string; amount: string; quarter_start: string; credited_at: string } | null;
  version: number; created_at: string; updated_at: string;
}
/** One line of progress: sourcing history plus (Insurance) the Insurance module's own stage changes and contacts. */
export interface SourcingEvent { id: string; origin: "sourcing" | "insurance"; kind: string; old_status: string; new_status: string; note: string; meta?: Record<string, unknown>; actor_name: string | null; created_at: string }
export interface CommonTarget { id: number; code: "I15" | "I16" | "I17" | "I18"; effective_from: string; version: number; target_value: string; min_average_ticket: string | null; weight: string; reason: string; created_at: string }
export interface SubmitInput {
  product: SourcingProduct; name: string; /** Optional organization metadata; not collected on the company-sourcing form. */ organization_name?: string; mobile: string; details?: string; estimated_value?: string | null;
  /** Insurance only: required by the server. */
  insurance_type?: number; insurance_type_details?: string;
  /** SIP / Lumpsum: required responsible RM. Loan: optional referring RM. */
  assigned_rm?: number | null;
  /** From a CFS client's profile: name and mobile come from the client; the server checks it is the caller's own client. */
  existing_client?: number | null;
  /** Loan only. */
  loan_need?: string; documents_held?: string[];
}
export type SourcingView = "all" | "mine" | "queue" | "assigned";

export const sourcingApi = {
  list: (f: { view?: SourcingView; product?: string; status?: string; search?: string; page?: number }) =>
    api<Paginated<SourcedProspect>>("/sourcing/prospects/", { query: { ...f } }),
  submit: (input: SubmitInput) => api<SourcedProspect>("/sourcing/prospects/", { method: "POST", body: input }),
  events: (id: number) => api<SourcingEvent[]>(`/sourcing/prospects/${id}/events/`),
  assign: (id: number, version: number, body: { claim?: boolean; employee?: number | null; reason?: string }) =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/assign/`, { method: "POST", body: { version, ...body } }),
  setStatus: (id: number, version: number, status: "IN_PROGRESS" | "FAILED" | "CANCELLED", note = "") =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/status/`, { method: "POST", body: { version, status, note } }),
  logActivity: (id: number, kind: "CALL" | "NOTE", note: string) =>
    api<SourcingEvent>(`/sourcing/prospects/${id}/activity/`, { method: "POST", body: { kind, note } }),
  linkTransaction: (id: number, version: number, transaction: number) =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/link-transaction/`, { method: "POST", body: { version, transaction } }),
  insuranceTypes: () => api<{ insurance_types: InsuranceTypeOption[] }>("/sourcing/insurance-types/"),
  transactionCandidates: (id: number, q = "") =>
    api<TransactionCandidate[]>(`/sourcing/prospects/${id}/transaction-candidates/`, { query: { q: q || undefined } }),
  targets: () => api<CommonTarget[]>("/sourcing/targets/"),
  setTarget: (body: { code: string; effective_from: string; target_value: string; min_average_ticket?: string | null; reason?: string }) =>
    api<CommonTarget>("/sourcing/targets/", { method: "POST", body }),

  // --- interactive workflow -------------------------------------------------------------------
  workspace: (id: number) => api<Workspace>(`/sourcing/prospects/${id}/workspace/`),
  stage: (id: number, version: number, stage: string, note = "") =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/stage/`, { method: "POST", body: { version, stage, note } }),
  logContact: (id: number, body: ContactInput) =>
    api<{ id: number }>(`/sourcing/prospects/${id}/contacts/`, { method: "POST", body }),
  /** Leads page Follow-ups panel (Loan and Operations). Read only; the server scopes it by department. */
  followUpPanel: (view: "pending" | "completed" = "pending", department = "") =>
    api<FollowUpPanel>("/sourcing/follow-up-panel/", { query: { view, ...(department ? { department } : {}) } }),
  addFollowUp: (id: number, body: { due_at: string; note?: string }) =>
    api<{ id: number }>(`/sourcing/prospects/${id}/followups/`, { method: "POST", body }),
  editFollowUp: (id: number, body: { due_at?: string; note?: string }) =>
    api<{ id: number }>(`/sourcing/followups/${id}/`, { method: "PATCH", body }),
  completeFollowUp: (id: number, outcome = "") =>
    api<{ id: number }>(`/sourcing/followups/${id}/complete/`, { method: "POST", body: { outcome } }),
  rescheduleFollowUp: (id: number, due_at: string, reason: string) =>
    api<{ id: number }>(`/sourcing/followups/${id}/reschedule/`, { method: "POST", body: { due_at, reason } }),
  cancelFollowUp: (id: number, reason: string) =>
    api<{ id: number }>(`/sourcing/followups/${id}/cancel/`, { method: "POST", body: { reason } }),
  addDocument: (id: number, body: { title: string; reference: string }) =>
    api<{ id: number }>(`/sourcing/prospects/${id}/documents/`, { method: "POST", body }),
  selectClientOwner: (id: number, version: number, rm: number, reason = "") =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/client-owner/`, { method: "POST", body: { version, rm, reason } }),
  notInterested: (id: number, version: number, reason: string) =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/not-interested/`, { method: "POST", body: { version, reason } }),
  reopen: (id: number, version: number, reason: string) =>
    api<SourcedProspect>(`/sourcing/prospects/${id}/reopen/`, { method: "POST", body: { version, reason } }),
  submitEvidence: (id: number, body: EvidenceInput) =>
    api<EvidenceResult>(`/sourcing/prospects/${id}/evidence/`, { method: "POST", body }),
  reverse: (id: number, reason: string) =>
    api<EvidenceResult>(`/sourcing/prospects/${id}/reverse/`, { method: "POST", body: { reason } }),
  relationshipManagers: () => api<RmRef[]>("/sourcing/relationship-managers/"),
  dashboard: (f: AdminFilters) => api<Dashboard>("/sourcing/admin/dashboard/", { query: { ...f } }),
  adminProspects: (f: AdminFilters & { page?: number }) =>
    api<Paginated<SourcedProspect>>("/sourcing/admin/prospects/", { query: { ...f } }),
  // --- Loan clients ---------------------------------------------------------------------------
  loanClients: (f: { search?: string; status?: string; owner?: string; source_employee?: string; loan_type?: string; page?: number }) =>
    api<Paginated<LoanClient>>("/loan-clients/", { query: { ...f } }),
  loanClient: (id: number) => api<LoanClientDetail>(`/loan-clients/${id}/`),
  loanClientStatus: (id: number, version: number, status: LoanClientStatus, reason = "") =>
    api<LoanClientDetail>(`/loan-clients/${id}/status/`, { method: "POST", body: { version, status, reason } }),
  loanClientOwner: (id: number, version: number, employee: number, reason = "") =>
    api<LoanClientDetail>(`/loan-clients/${id}/owner/`, { method: "POST", body: { version, employee, reason } }),
  loanClientNote: (id: number, note: string) =>
    api<LoanClientDetail>(`/loan-clients/${id}/note/`, { method: "POST", body: { note } }),
};

// --- interactive workflow types ---------------------------------------------------------------
export interface FlowStage { code: string; label: string; kind: "system" | "manual" }
export interface Abilities {
  can_work: boolean; can_assign: boolean; can_claim: boolean; can_select_rm: boolean; can_submit_evidence: boolean;
  can_reopen: boolean; can_reverse: boolean; can_manage_followups: boolean; read_only: boolean;
}
export interface WsContact {
  id: number; contacted_at: string; mode: string; mode_label: string; outcome: string; outcome_label: string;
  notes: string; next_followup_at: string | null; caller: EmpRef | null;
}
export interface WsFollowUp {
  id: number; due_at: string; note: string; status: "PENDING" | "COMPLETED" | "RESCHEDULED" | "CANCELLED";
  status_label: string; assigned_employee: EmpRef | null; overdue: boolean; reschedule_reason: string;
  outcome: string; closed_at: string | null; rescheduled_from: number | null;
}
export interface PanelFollowUp {
  id: number; lead_id: number; lead_no: string; name: string; department: { code: string; name: string }; product: string;
  assigned_employee: EmpRef | null; due_at: string; note: string; outcome: string; status: string;
  state: "OVERDUE" | "TODAY" | "UPCOMING" | "COMPLETED"; closed_at: string | null; can_manage: boolean;
}
export interface FollowUpPanel {
  enabled: boolean; as_of: string; departments: string[]; view: "pending" | "completed";
  counts: { overdue: number; today: number; upcoming: number; completed: number }; truncated: boolean; results: PanelFollowUp[];
}
export interface WsAssignment {
  id: number; kind: "PROCESSING" | "CLIENT_OWNER"; kind_label: string; employee: EmpRef; previous_employee: EmpRef | null;
  assigned_by: string | null; assigned_at: string; reason: string;
}
export interface WsDocument { id: number; title: string; reference: string; uploaded_by: string | null; created_at: string }
export interface WsEvidence {
  id: number; reference: string; event_date: string; amount: string; instalment_amount: string | null; category: string;
  proof_ref: string; details: Record<string, unknown>; transaction: number | null; submitted_by: string | null;
  submitted_at: string; auto_verified_at: string; voided: boolean; voided_at: string | null; void_reason: string;
}
export interface ClientRef { type: "insurance" | "loan" | "crm"; id: number; code: string; name: string; owner_id?: number; linked?: boolean }
export interface RmRef { id: number; full_name: string; department: string }
export interface Workspace {
  id: number; version: number;
  info: {
    name: string; mobile: string; product: SourcingProduct; product_label: string; source_employee: EmpRef | null;
    processing_department: { code: string; name: string }; processing_employee: EmpRef | null; client_owner: EmpRef | null;
    expected_value: string | null; details: string; stage: string; stage_label: string; status: SourcingStatus;
    status_label: string; close_reason: string; created_at: string; last_activity: string | null;
  };
  flow: FlowStage[]; stage_options: { code: string; label: string }[]; abilities: Abilities;
  contacts: WsContact[]; followups: WsFollowUp[]; assignments: WsAssignment[]; documents: WsDocument[];
  evidence: WsEvidence[]; client: ClientRef | null;
  credit: { state: string; amount: string; quarter_start: string; credited_at: string; reversal_reason: string } | null;
  assignable_employees: EmpRef[]; relationship_managers: RmRef[];
}
export interface ContactInput { contacted_at: string; mode: string; outcome: string; notes: string; next_followup_at?: string | null }
export interface EvidenceInput {
  reference?: string; event_date?: string | null; amount?: string | null; instalment_amount?: string | null; category?: string;
  folio_no?: string; proof_ref?: string; crm_transaction?: number | null;
  confirm_policy_issued?: boolean;
  client?: { name?: string; mobile: string; email?: string };
  policy?: {
    company: number; policy_number: string; premium_amount: string; premium_frequency: string; sum_insured?: string | null;
    start_date: string; expiry_date: string; renewal_date?: string | null; policy_issued_on: string; evidence_ref: string;
  };
}
export interface EvidenceResult {
  prospect_id: number; status: SourcingStatus; stage: string; already_completed: boolean; client: ClientRef | null;
  credit: { state: string; amount: string; quarter_start: string } | null;
}
export interface AdminFilters {
  product?: string; department?: string; source_employee?: string; processing_employee?: string; rm?: string;
  stage?: string; status?: string; completion?: string; date_from?: string; date_to?: string; search?: string; quarter?: string;
}
export interface Dashboard {
  quarter_start: string; quarter_label: string;
  totals: {
    prospects: number; by_status: Record<string, number>; not_interested: number; failed_or_cancelled: number;
    evidence_submissions: number; auto_verified: number; clients_created: number; pending_followups: number;
    overdue_followups: number; credited_total: string;
  };
  by_product: { product: string; total: number; completed: number }[];
  by_department: { department: string; total: number; open: number; completed: number }[];
  employees: {
    employee: EmpRef; submitted: number; completed: number; not_interested: number;
    credit_by_product: Record<string, { amount: string; count: number }>;
  }[];
  targets: { code: string; product: string; target: string | null; min_average_ticket: string | null;
    employees: { employee: EmpRef; achieved: string; pct: string | null }[] }[];
}
export type LoanClientStatus = "ACTIVE" | "CLOSED" | "INACTIVE";
export interface LoanClient {
  id: number; client_code: string; name: string; mobile: string; email: string; status: LoanClientStatus; status_label: string;
  owner: EmpRef | null; source_employee: EmpRef | null; prospect: number; loan_count?: number; total_disbursed?: string;
  last_disbursed_on?: string | null; last_loan_type?: string | null; last_reference?: string | null; version: number; created_at: string;
}
export interface LoanClientDetail {
  client: LoanClient;
  loans: { id: number; prospect: number; reference: string; event_date: string; amount: string; loan_type: string; proof_ref: string;
    crm_transaction: number | null; source_employee: EmpRef | null; processing_employee: EmpRef | null }[];
  history: { id: number; action: string; note: string; changes: Record<string, unknown>; actor_name: string | null; created_at: string }[];
  owners: EmpRef[];
  abilities: { can_change_owner: boolean; can_set_status: boolean; can_note: boolean };
}
