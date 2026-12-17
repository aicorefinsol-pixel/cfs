/** Portfolio Package 3: product-change proposals, Operations tasks, independent reviews and escalations.
 * Every endpoint answers 404 while the feature is off. Amounts are exact decimal STRINGS, or null
 * (= unavailable, never zero). */
import { api } from "../../api/apiClient";
import type { AssetClass } from "./holdingsApi";

export type AreaCode = "LUMP_SUM" | "SIP_MONTHLY" | "INSURANCE_PREMIUM_COVER" | "LOAN_SANCTIONED" | "LOAN_OUTSTANDING";
/** required = an existing product must be closed Full/Partial; optional = may be; none = no replacement concept. */
export type ClosureRule = "required" | "optional" | "none";
/** What a section does with the area: "" = change / switch (the default); the others exit or stop what the client holds. */
export type ActionCode = "PARTIAL_REDEMPTION" | "FULL_REDEMPTION" | "SIP_STOP";
export type SectionAction = "" | ActionCode;
export type StopSource = "BASELINE_MANDATE" | "EXECUTED_TASK";
export interface StopTarget { source: StopSource; id: number; product_name: string; amount: string | null; }
export interface Area { code: AreaCode; label: string; asset_class: AssetClass; value_bearing: boolean; closure?: ClosureRule; actions?: ActionCode[]; }
export const isRedemption = (a: SectionAction | undefined) => a === "PARTIAL_REDEMPTION" || a === "FULL_REDEMPTION";
/** The closure rule of an area; older servers without the field fall back to value_bearing. */
export const closureRule = (area: Area | undefined): ClosureRule => area?.closure ?? (area?.value_bearing ? "required" : "none");
export interface PortfolioAccess {
  enabled: true; areas: Area[]; action_labels?: Partial<Record<ActionCode, string>>; can_execute: boolean; can_independent_review: boolean; can_handle_escalations: boolean;
  /** Admin (not Boss) may decide cancellation requests; absent on older servers. */
  can_decide_cancellations?: boolean;
}
export interface ProductOption { id: number; code: string; name: string; provider: string; category: { id: number; code: string; name: string }; }
export interface CategoryOption { id: number; code: string; name: string; }

export interface ExistingRef { position_id: number; product_name: string; identifier_label: string; amount: string | null; }
export interface Section {
  id: number; area: AreaCode; area_label: string; existing: ExistingRef | null;
  product: { id: number; name: string; provider: string } | null; manual_product_name: string; product_display: string;
  category: { id: number; name: string }; amount: string | null; reason: string; evidence_reference: string;
  action?: SectionAction; action_label?: string; stop_target?: StopTarget | null;
  /** Set when this section is a retry of a cancelled task. */
  retry_of_task_id?: number | null;
}
export type ReviewStatusNew = "DRAFT" | "SUBMITTED" | "RETURNED" | "APPROVED" | "REJECTED" | "RECOMMENDED";
export interface Decision { action: string; comment: string; actor_name: string; created_at: string; }
export type TaskStatus = "PENDING" | "EXECUTED" | "CANCELLED";
export interface TaskSummary {
  id: number; area_label: string; product_display: string; status: TaskStatus; action?: SectionAction; action_label?: string;
  retry_of?: { id: number } | null; retried_by?: { id: number; status: string }[]; can_retry?: boolean;
  /** Only on a CANCELLED task. */
  cancellation?: { reason: string; decision_note: string; decided_by_name: string | null; decided_at: string | null } | null;
  review_status: "PENDING" | "SATISFACTORY" | "EXCEPTION_RAISED" | null; escalation_open: boolean;
}
export interface Revision {
  number: number; status: "DRAFT" | "SUBMITTED"; version: number; confirms_no_change: boolean; notes: string; sections: Section[];
}
export interface HistoryRevision {
  number: number; status: string; submitted_at: string | null; confirms_no_change: boolean; notes: string; sections: Section[];
  decision: Decision | null;
}
export type BaselineStatus = "CURRENT" | "STALE" | "MISSING" | "NOT_APPLICABLE";
export interface Capabilities { can_edit: boolean; can_submit: boolean; can_revise: boolean; can_accept_all: boolean; can_reject_all: boolean; }
export interface ReviewChanges {
  review_id: number; client_id: number; status: ReviewStatusNew; review_version: number; uses_metric_lines?: boolean; current_revision: Revision;
  history: HistoryRevision[]; capabilities: Capabilities; tasks: TaskSummary[]; baseline_status?: BaselineStatus | null;
}

export interface SectionInput {
  area: AreaCode; existing_position_id: number | null; product_id: number | null; manual_product_name: string;
  category_id: number; amount: string | null; reason: string; evidence_reference: string;
  action: SectionAction; stop_source: "" | StopSource; stop_id: number | null; retry_of_task_id?: number | null;
}
export interface DraftInput { revision_version: number; notes: string; confirms_no_change: boolean; sections: SectionInput[]; }

export type IdentifierKind = "FOLIO" | "ACCOUNT" | "POLICY" | "LOAN";
export interface MandateStage { by: string | null; at: string | null; reference: string; }
export interface MandateTask {
  id: number; task_id: number; requirement_note: string; version: number;
  submission: MandateStage & { status: "NOT_SENT" | "SENT" };
  registration: MandateStage & { status: "PENDING" | "REGISTERED" };
  activation: MandateStage & { status: "NOT_ACTIVATED" | "ACTIVATED" };
  can_act: boolean;
}
export interface Execution {
  executed_by_name: string; executed_at: string; execution_date: string; closure: string; executed_amount: string | null;
  identifier_kind: string; identifier_value: string; evidence_reference: string; remarks: string;
}
export interface TaskReview {
  id: number; status: "PENDING" | "SATISFACTORY" | "EXCEPTION_RAISED"; reviewer_name: string | null; reviewed_at: string | null;
  remarks: string; version: number; can_review: boolean;
}
export interface TaskEvent { action: string; actor_name: string; created_at: string; details: Record<string, unknown>; }
export interface ClientRef { id: number; name: string; client_code: string; }
export interface CancellationInfo {
  id: number; status: "PENDING" | "APPROVED" | "REJECTED"; reason: string; requested_by_name: string; requested_at: string;
  decided_by_name: string | null; decided_at: string | null; decision_note: string; version: number; can_decide: boolean;
}
export interface CancellationItem extends CancellationInfo {
  task: { id: number; review_id: number; client: ClientRef; area_label: string; action_label: string; product_display: string; status: TaskStatus };
}
export interface PortfolioTask {
  id: number; review_id: number; client: ClientRef; area: AreaCode; area_label: string; existing: ExistingRef | null;
  product_display: string; category: { id: number; name: string }; amount: string | null; reason: string; evidence_reference: string;
  status: TaskStatus; version: number; created_at: string; can_execute: boolean; execution: Execution | null;
  review: TaskReview | null; escalation: { id: number; status: string; reason_code?: string } | null; mandate_tasks: MandateTask[]; events: TaskEvent[];
  action?: SectionAction; action_label?: string; stop_target?: StopTarget | null;
  retry_of?: { id: number } | null; retried_by?: { id: number; status: string }[]; cancellation?: CancellationInfo | null;
  can_request_cancellation?: boolean;
}
export interface ExecuteInput {
  version: number; execution_date: string; closure: "FULL" | "PARTIAL" | ""; executed_amount: string | null;
  identifier_kind: IdentifierKind | ""; identifier_value: string; evidence_reference: string; remarks: string;
}
export interface ExecutionReviewItem { id: number; status: TaskReview["status"]; version: number; can_review: boolean; task: PortfolioTask; }
export interface DecideInput { version: number; outcome: "SATISFACTORY" | "EXCEPTION_RAISED"; remarks: string; evidence_reference: string; }
export interface Escalation {
  id: number; status: "OPEN" | "RESOLVED"; reason_code: string; review_id: number; task_id: number; client: ClientRef; opened_at: string;
  resolved_by_name: string | null; resolved_at: string | null; resolution_note: string; version: number;
  eligible_admin_exists: boolean; can_resolve: boolean;
  /** EXECUTION = an approved task still PENDING with nobody eligible in Operations (a signal only: the task stays pending);
   * REVIEW = no eligible independent reviewer. Older servers omit these; treat a missing kind as REVIEW. */
  kind?: "EXECUTION" | "REVIEW"; task_status?: TaskStatus; eligible_executor_exists?: boolean;
}
export type MandateStageName = "send" | "register" | "activate";

const R = "/portfolio-reviews";
export const portfolioChangesApi = {
  access: () => api<PortfolioAccess>(`${R}/access/`),
  products: (q: string) => api<ProductOption[]>(`${R}/products/`, { query: { q } }),
  categories: () => api<CategoryOption[]>(`${R}/categories/`),
  get: (id: number) => api<ReviewChanges>(`${R}/${id}/changes/`),
  saveDraft: (id: number, body: DraftInput) => api<ReviewChanges>(`${R}/${id}/changes/draft/`, { method: "PUT", body }),
  submit: (id: number, body: { review_version: number; notes?: string; confirms_no_change?: boolean }) =>
    api<ReviewChanges>(`${R}/${id}/changes/submit/`, { method: "POST", body }),
  revise: (id: number, review_version: number) => api<ReviewChanges>(`${R}/${id}/changes/revise/`, { method: "POST", body: { review_version } }),
  acceptAll: (id: number, body: { review_version: number; remarks: string }) => api<ReviewChanges>(`${R}/${id}/accept-all/`, { method: "POST", body }),
  rejectAll: (id: number, body: { review_version: number; reason: string }) => api<ReviewChanges>(`${R}/${id}/reject-all/`, { method: "POST", body }),

  tasks: (status?: string) => api<{ results: PortfolioTask[] }>("/portfolio-tasks/", { query: { status } }),
  task: (id: number) => api<PortfolioTask>(`/portfolio-tasks/${id}/`),
  execute: (id: number, body: ExecuteInput) => api<PortfolioTask>(`/portfolio-tasks/${id}/execute/`, { method: "POST", body }),
  createMandate: (id: number, requirement_note: string) =>
    api<MandateTask>(`/portfolio-tasks/${id}/mandate-tasks/`, { method: "POST", body: { requirement_note } }),
  mandateStage: (id: number, stage: MandateStageName, body: { version: number; reference: string }) =>
    api<MandateTask>(`/portfolio-mandate-tasks/${id}/${stage}/`, { method: "POST", body }),

  reviews: (status?: string) => api<{ results: ExecutionReviewItem[] }>("/portfolio-execution-reviews/", { query: { status } }),
  decide: (id: number, body: DecideInput) => api<ExecutionReviewItem>(`/portfolio-execution-reviews/${id}/decide/`, { method: "POST", body }),

  escalations: (status?: string) => api<{ results: Escalation[] }>("/portfolio-escalations/", { query: { status } }),
  requestCancellation: (id: number, reason: string) =>
    api<PortfolioTask>(`/portfolio-tasks/${id}/cancellation-requests/`, { method: "POST", body: { reason } }),
  cancellations: (status?: string) => api<{ results: CancellationItem[] }>("/portfolio-cancellations/", { query: { status } }),
  decideCancellation: (id: number, body: { version: number; approve: boolean; note: string }) =>
    api<CancellationItem>(`/portfolio-cancellations/${id}/decide/`, { method: "POST", body }),
  /** The RM retries a cancelled task: a fresh linked section in the client's open draft review (or a newly opened review). */
  retryTask: (taskId: number) => api<{ review_id: number; changes: ReviewChanges }>(`/portfolio-tasks/${taskId}/retry/`, { method: "POST" }),

  resolve: (id: number, body: { version: number; note: string }) => api<Escalation>(`/portfolio-escalations/${id}/resolve/`, { method: "POST", body }),
};

/** Identifier kinds that make sense for an area. */
export function identifierKindsFor(area: AreaCode): IdentifierKind[] {
  if (area === "INSURANCE_PREMIUM_COVER") return ["POLICY"];
  if (area === "LOAN_SANCTIONED" || area === "LOAN_OUTSTANDING") return ["LOAN"];
  return ["FOLIO", "ACCOUNT"];
}

/** An optional amount: blank = null (unavailable), never zero. Returns undefined when the text is not an amount. */
export function parseOptionalAmount(text: string): string | null | undefined {
  const t = text.trim();
  if (t === "") return null;
  return /^\d{1,15}(\.\d{1,2})?$/.test(t) ? t : undefined;
}

/** Executed amounts must be strictly positive when given (blank = unavailable, never 0). */
export const POSITIVE_AMOUNT_MESSAGE = "Enter an amount greater than zero, or leave it blank if it is not available.";
export const isZeroOrNegativeAmount = (text: string) => /^\s*-/.test(text) || (/^\s*\d+(\.\d*)?\s*$/.test(text) && Number(text) === 0);
