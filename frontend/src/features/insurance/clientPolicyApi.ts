/** Insurance Client Master, insurers, policies and renewals (Stage C, 2 Nov 2026).
 * Types and calls for the 16 Stage B endpoints under /api/v1/insurance/. Kept apart from the
 * CFS Client Master (features/crm, /clients/): these are separate records with separate rules.
 * The server is the security boundary; every call is refused there without Insurance access. */
import { api } from "../../api/apiClient";
import type { InsuranceEmployee, InsuranceOption, Paginated } from "../../api/types";

// --- shared ---------------------------------------------------------------------------------

export interface InsuranceHistoryRow {
  id: number;
  event_type: string;
  changes: Record<string, unknown>;
  actor_name: string | null;
  created_at: string;
}

// --- insurers -------------------------------------------------------------------------------

export interface InsuranceCompany {
  id: number;
  name: string;
  portal_name: string;
  portal_url: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

/** Create: no is_active (a new insurer is always active). */
export interface InsuranceCompanyCreateInput {
  name: string;
  portal_name?: string;
  portal_url?: string;
}

/** Partial edit, including deactivate / reactivate. Insurers are never deleted. */
export interface InsuranceCompanyUpdateInput {
  name?: string;
  portal_name?: string;
  portal_url?: string;
  is_active?: boolean;
}

// --- clients --------------------------------------------------------------------------------

export interface InsuranceProspectRef {
  id: number;
  serial: string;
  name: string;
  status: string;
}

export interface InsuranceClient {
  id: number;
  name: string;
  mobile: string;
  email: string;
  address: string;
  remarks: string;
  responsible_employee: InsuranceEmployee | null;
  source_prospect: InsuranceProspectRef | null;
  is_active: boolean;
  active_policy_count: number;
  /** Requirement 4: the RM of the client's FIRST business received (attribution). */
  original_business_rm: InsuranceEmployee | null;
  first_business_received_on: string | null;
  version: number;
  created_by_name: string | null;
  updated_by_name: string | null;
  created_at: string;
  updated_at: string;
  /** Detail reads only: what the server allows this user on the CRM-link controls. */
  capabilities?: { view_crm_links: boolean; hand_over_responsibility: boolean };
}

export interface InsuranceClientInput {
  name: string;
  mobile: string;
  email?: string;
  address?: string;
  remarks?: string;
  responsible_employee?: number | null;
  source_prospect?: number | null;
  confirm_duplicate?: boolean;
}

export interface InsuranceClientUpdateInput {
  version: number;
  name?: string;
  mobile?: string;
  email?: string;
  address?: string;
  remarks?: string;
  responsible_employee?: number | null;
  confirm_duplicate?: boolean;
}

export interface DuplicateInsuranceClient {
  id: number;
  name: string;
  mobile: string;
  is_active: boolean;
  matched_on: string[];
}

export interface InsuranceClientFilters {
  q?: string;
  active?: boolean;
  responsible?: string;
  page?: number;
}

// --- policies -------------------------------------------------------------------------------

export type PolicyStatus = "ACTIVE" | "LAPSED" | "CANCELLED";
export type PremiumFrequency = "ANNUAL" | "HALF_YEARLY" | "QUARTERLY" | "MONTHLY" | "SINGLE";
export type RenewalBucket = "overdue" | "grace" | "today" | "days_1_7" | "days_8_15" | "days_16_30" | "days_30_plus";
export type PolicyAction = "lapse" | "cancel" | "reinstate";
/** Renewal status of the current term; separate from the lifecycle PolicyStatus.
 * With a renewal case: the case status. Without one: PENDING (due within 30 days), UPCOMING
 * (within 90 days) or NOT_DUE; DECLINED for a decline recorded before cases existed. */
export type RenewalStatus =
  | "PENDING" | "CONTACTED" | "QUOTATION_SENT" | "AWAITING_CLIENT" | "DECLINED" | "LOST"
  | "NOT_APPLICABLE" | "UPCOMING" | "NOT_DUE"
  /** 4 Nov 2026: the current term came from a completed renewal and the next one is not due. */
  | "RENEWED";
export type RenewalDecision = "decline" | "reopen";
export type RenewalFilter = "pending" | "declined" | "renewed";

export interface RenewalDeclined {
  reason: string;
  declined_at: string;
  declined_by_name: string | null;
}

export interface InsurancePolicyTerm {
  id: number;
  sequence: number;
  policy_number: string;
  premium_amount: string;
  premium_input: string;
  premium_frequency: PremiumFrequency;
  premium_frequency_label: string;
  sum_insured: string | null;
  sum_insured_input: string;
  start_date: string;
  expiry_date: string;
  /** Separate renewal anchor (never replaces start or expiry). Null = not recorded. */
  renewal_date?: string | null;
  /** The date the renewal workflow runs on: the renewal date, else the expiry date. */
  renewal_due?: string;
  renewal_date_basis?: "" | "ENTERED" | "ROLLED" | "BACKFILL_EXPIRY";
  renewed_from: number | null;
  renewed_on: string | null;
  superseded_at: string | null;
  created_at: string;
}

export interface InsurancePolicy {
  id: number;
  client: { id: number; name: string; mobile: string; is_active: boolean };
  company: { id: number; name: string; portal_name: string; portal_url: string; is_active: boolean };
  insurance_type: InsuranceOption;
  /** Requirement 3: custom text when the type is "Other"; blank otherwise. */
  insurance_type_details: string;
  /** "Other: Marine cargo" or the type's label. */
  insurance_type_display: string;
  responsible_employee: InsuranceEmployee | null;
  portal_name: string;
  portal_url: string;
  status: PolicyStatus;
  status_label: string;
  current_term: InsurancePolicyTerm | null;
  renewal_status: RenewalStatus;
  renewal_declined: RenewalDeclined | null;
  /** The current term's renewal case, once opened (30 days before expiry). */
  renewal_case_id?: number | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface InsurancePolicyDetail extends InsurancePolicy {
  terms: InsurancePolicyTerm[];
}

export interface TermInput {
  premium_amount: string;
  premium_frequency: PremiumFrequency;
  sum_insured?: string | null;
  start_date: string;
  expiry_date: string;
  renewal_date?: string | null;
}

export interface InsurancePolicyInput extends TermInput {
  client: number;
  company: number;
  insurance_type: number;
  insurance_type_details?: string;
  policy_number: string;
  responsible_employee?: number | null;
  portal_name?: string;
  portal_url?: string;
}

export interface InsurancePolicyUpdateInput {
  version: number;
  responsible_employee?: number | null;
  portal_name?: string;
  portal_url?: string;
}

export interface InsurancePolicyRenewInput extends TermInput {
  version: number;
  policy_number?: string;
  /** Actual renewal completion date (default today, IST; never in the future). */
  renewed_on?: string | null;
}

export interface InsurancePolicyFilters {
  client?: number;
  company?: number;
  insurance_type?: number;
  status?: PolicyStatus;
  bucket?: RenewalBucket;
  renewal?: RenewalFilter;
  month?: string;
  responsible?: string;
  q?: string;
  page?: number;
}

export interface RenewalSummary {
  as_of: string;
  month: string;
  buckets: Record<RenewalBucket, number>;
  pending_count: number;
  lapsed_count: number;
  declined_count: number;
  renewed_count: number;
}


export type PremiumInstallmentStatus = "PENDING" | "UNVERIFIED" | "PAID" | "VOID";

export interface PremiumInstallment {
  id: number;
  sequence: number;
  due_date: string;
  amount_due: string;
  status: PremiumInstallmentStatus;
  status_label: string;
  paid_on: string | null;
  payment_reference: string;
  payment_notes: string;
  paid_by_name: string | null;
  is_overdue: boolean;
  days_until_due: number;
  version: number;
}

export interface PremiumInstallmentSchedule {
  term_id: number | null;
  premium_frequency: PremiumFrequency | null;
  annual_premium: string | null;
  total_installments: number;
  pending_count: number;
  unverified_count: number;
  unverified_total: string;
  paid_count: number;
  paid_total: string;
  due_total: string;
  installments: PremiumInstallment[];
}

export interface PremiumInstallmentPaymentInput {
  version: number;
  paid_on?: string | null;
  payment_reference?: string;
  notes?: string;
}

// --- calls (the 16 endpoints) ---------------------------------------------------------------

export const insuranceCompanyApi = {
  list: (active?: boolean) =>
    api<InsuranceCompany[]>("/insurance/companies/", { query: { active } }),
  create: (input: InsuranceCompanyCreateInput) =>
    api<InsuranceCompany>("/insurance/companies/", { method: "POST", body: input }),
  get: (id: number) => api<InsuranceCompany>(`/insurance/companies/${id}/`),
  update: (id: number, input: InsuranceCompanyUpdateInput) =>
    api<InsuranceCompany>(`/insurance/companies/${id}/`, { method: "PATCH", body: input }),
};

export const insuranceClientApi = {
  list: (filters: InsuranceClientFilters) =>
    api<Paginated<InsuranceClient>>("/insurance/clients/", { query: { ...filters } }),
  create: (input: InsuranceClientInput) =>
    api<InsuranceClient>("/insurance/clients/", { method: "POST", body: input }),
  get: (id: number) => api<InsuranceClient>(`/insurance/clients/${id}/`),
  update: (id: number, input: InsuranceClientUpdateInput) =>
    api<InsuranceClient>(`/insurance/clients/${id}/`, { method: "PATCH", body: input }),
  history: (id: number) => api<InsuranceHistoryRow[]>(`/insurance/clients/${id}/history/`),
  setActive: (id: number, version: number, active: boolean) =>
    api<InsuranceClient>(`/insurance/clients/${id}/active/`, { method: "POST", body: { version, active } }),
  linkProspect: (id: number, version: number, prospect: number) =>
    api<InsuranceClient>(`/insurance/clients/${id}/link-prospect/`, { method: "POST", body: { version, prospect } }),
  unlinkProspect: (id: number, version: number) =>
    api<InsuranceClient>(`/insurance/clients/${id}/unlink-prospect/`, { method: "POST", body: { version } }),
  /** Insurance Manager only: clients with no responsible employee. */
  unassigned: (filters: { q?: string; page?: number }) =>
    api<Paginated<InsuranceClient>>("/insurance/unassigned-clients/", { query: { ...filters } }),
  /** Insurance Manager only. Returns the client even if it has just left the manager's own scope. */
  assign: (id: number, version: number, responsible_employee: number) =>
    api<InsuranceClient>(`/insurance/clients/${id}/assign/`, { method: "POST", body: { version, responsible_employee } }),
};

export const insurancePolicyApi = {
  list: (filters: InsurancePolicyFilters) =>
    api<Paginated<InsurancePolicy>>("/insurance/policies/", { query: { ...filters } }),
  create: (input: InsurancePolicyInput) =>
    api<InsurancePolicyDetail>("/insurance/policies/", { method: "POST", body: input }),
  get: (id: number) => api<InsurancePolicyDetail>(`/insurance/policies/${id}/`),
  update: (id: number, input: InsurancePolicyUpdateInput) =>
    api<InsurancePolicyDetail>(`/insurance/policies/${id}/`, { method: "PATCH", body: input }),
  history: (id: number) => api<InsuranceHistoryRow[]>(`/insurance/policies/${id}/history/`),
  installments: (id: number) =>
    api<PremiumInstallmentSchedule>(`/insurance/policies/${id}/installments/`),
  markInstallmentPaid: (id: number, input: PremiumInstallmentPaymentInput) =>
    api<PremiumInstallment>(`/insurance/premium-installments/${id}/paid/`, { method: "POST", body: input }),
  renew: (id: number, input: InsurancePolicyRenewInput) =>
    api<InsurancePolicyDetail>(`/insurance/policies/${id}/renew/`, { method: "POST", body: input }),
  /** Record or correct the renewal date of the current term (start and expiry are untouched). */
  setRenewalDate: (id: number, version: number, renewal_date: string, reason = "") =>
    api<InsurancePolicyDetail>(`/insurance/policies/${id}/renewal-date/`, {
      method: "POST", body: { version, renewal_date, reason },
    }),
  /** Active policies whose current term has no renewal date (the scheduler uses expiry for them). */
  renewalDateGaps: (page = 1) =>
    api<Paginated<InsurancePolicy>>("/insurance/policies/renewal-date-gaps/", { query: { page } }),
  action: (id: number, action: PolicyAction, version: number) =>
    api<InsurancePolicyDetail>(`/insurance/policies/${id}/${action}/`, { method: "POST", body: { version } }),
  /** Client declined renewal, or reopen a decline. Reason mandatory; never creates a term. */
  renewalDecision: (id: number, decision: RenewalDecision, version: number, reason: string) =>
    api<InsurancePolicyDetail>(`/insurance/policies/${id}/${decision}-renewal/`, { method: "POST", body: { version, reason } }),
};

export const insuranceRenewalApi = {
  summary: (month?: string) =>
    api<RenewalSummary>("/insurance/renewals/summary/", { query: { month } }),
};

// --- Business RM onboarding (Requirement 4, 3 Nov 2026) ---------------------------------------

/** A CRM business record from an RM (Insurance KPI bucket), read only. */
export interface RmBusinessRecord {
  id: number;
  transaction_date: string;
  client: { name: string; mobile: string };
  rm: InsuranceEmployee;
  product: string;
  amount: string;
  frequency: string;
  external_ref: string;
  record_status: string;
  onboarded: { receipt_id: number; client_id: number; client_name: string } | null;
}

export interface RmBusinessFilters {
  q?: string;
  onboarded?: boolean;
  page?: number;
}

/** The verified CRM business record behind a receipt. Every value is read only from the CRM
 * record; the 5 Nov 2026 fields are optional so older responses still type-check. */
export interface BusinessReceiptSource {
  id: number;
  external_ref: string;
  product: string;
  transaction_date: string;
  status?: string;
  amount?: string;
  frequency?: string;
  frequency_display?: string;
  annualized_amount?: string;
  verified_at?: string | null;
  verified_by_name?: string | null;
}

export interface BusinessReceipt {
  id: number;
  client: { id: number; name: string; mobile: string; is_active: boolean };
  referring_rm: InsuranceEmployee;
  received_on: string;
  /** The verified CRM business record this came from (status read only); null = recorded by hand
   * before 4 Nov 2026. */
  source_transaction: BusinessReceiptSource | null;
  /** Whether a reviewer verified the CRM identity link; null without a CRM record. */
  identity_verified?: boolean | null;
  company: { id: number; name: string; portal_name: string; portal_url: string; is_active: boolean } | null;
  insurance_type: InsuranceOption | null;
  insurance_type_details: string;
  insurance_type_display: string;
  policy_details: string;
  version: number;
  created_by_name: string | null;
  created_at: string;
  updated_by_name: string | null;
  updated_at: string;
}

/** Exactly one of client / new_client. With source_transaction the RM and date come from the
 * RM's record. Never creates a policy. */
export interface OnboardBusinessInput {
  client?: number;
  new_client?: InsuranceClientInput;
  source_transaction?: number;
  referring_rm?: number;
  received_on?: string;
  company?: number | null;
  insurance_type?: number | null;
  insurance_type_details?: string;
  policy_details?: string;
}

export interface OnboardResult {
  receipt: BusinessReceipt;
  client: InsuranceClient;
}

export interface BusinessReceiptCorrection {
  version: number;
  reason: string;
  referring_rm?: number;
  received_on?: string;
  company?: number | null;
  insurance_type?: number | null;
  insurance_type_details?: string;
  policy_details?: string;
}

export const insuranceBusinessApi = {
  queue: (filters: RmBusinessFilters) =>
    api<Paginated<RmBusinessRecord>>("/insurance/rm-business/", { query: { ...filters } }),
  onboard: (input: OnboardBusinessInput) =>
    api<OnboardResult>("/insurance/business-receipts/", { method: "POST", body: input }),
  get: (id: number) => api<BusinessReceipt>(`/insurance/business-receipts/${id}/`),
  correct: (id: number, input: BusinessReceiptCorrection) =>
    api<BusinessReceipt>(`/insurance/business-receipts/${id}/`, { method: "PATCH", body: input }),
  forClient: (clientId: number) =>
    api<BusinessReceipt[]>(`/insurance/clients/${clientId}/business-receipts/`),
};
