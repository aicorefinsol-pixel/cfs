import { api } from "../../api/apiClient";

export interface ReviewRow {
  ref: string; source: "CFS_LEADS" | "INSURANCE_LEADS" | "LOAN_LEADS" | "HR_HIRING"; source_id: number;
  employee: { id: number; name: string; department: string } | null; related: string; stage_label: string;
  original_due_at: string; completed_at: string | null; overdue_seconds: number | null; reason: string | null;
  reason_submitted_at: string | null; review_status: string; reviewed_by: string | null; reviewed_at: string | null; admin_comment: string;
}
export interface ReviewCase extends ReviewRow { log: { kind: string; status_after: string; comment: string; by: string; at: string }[]; can_review: boolean }
export interface ReviewQueue { count: number; page: number; page_size: number; results: ReviewRow[]; can_review: boolean; read_only: boolean }

/** 21 Dec 2026: employee accounts call the CFS leads list "Leads"; Admin accounts keep "CFS Pipeline" (label only). */
export const sourceLabel = (source: string, isAdmin: boolean) => (source === "CFS_LEADS" && !isAdmin ? "Leads" : SOURCES[source]);
export const SOURCES: Record<string, string> = { CFS_LEADS: "CFS Pipeline", INSURANCE_LEADS: "Insurance Leads", LOAN_LEADS: "Loan Leads", HR_HIRING: "HR Hiring" };
export const STATUSES: Record<string, string> = {
  PENDING_REVIEW: "Pending review", ACCEPTED: "Accepted", REJECTED: "Rejected", CLARIFICATION_REQUIRED: "Clarification required", NO_REASON: "Reason not submitted",
};

export const reviewApi = {
  queue: (query: Record<string, string | number | undefined>) => api<ReviewQueue>("/reason-review/", { query }),
  get: (ref: string) => api<ReviewCase>(`/reason-review/${encodeURIComponent(ref)}/`),
  review: (ref: string, decision: string, comment: string) =>
    api<ReviewCase>(`/reason-review/${encodeURIComponent(ref)}/review/`, { method: "POST", body: { decision, comment } }),
};
