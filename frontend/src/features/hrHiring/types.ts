export interface HiringMatrix {
  id: number; version: number; jd_weight: string; interview_weight: string; close_weight: string; total: string;
  effective_from: string; note: string; created_at: string; created_by: string | null; in_use?: boolean;
}
export interface HiringAccess {
  is_hr: boolean; is_admin: boolean; is_boss: boolean; can_read_all: boolean; can_review_center: boolean;
  sla_working_days: number; matrix: HiringMatrix | null; hr_kra_maximum: string;
}
export interface Person { id: number; name: string; department?: string }
export interface SlaView {
  state: "RUNNING" | "ON_HOLD" | "OVERDUE" | "DONE" | "DONE_LATE" | "CANCELLED";
  initiated_at: string; original_due_at: string; due_at: string; sla_working_days: number;
  seconds_remaining: number; working_days_remaining: number | null; overdue_seconds: number; server_now: string;
  on_hold_since: string | null; hold_request_pending: number | null; reason_required: boolean;
}
export interface StageView {
  stage: "JD" | "INTERVIEW" | "CLOSE"; label: string; weight: string; completed_at: string | null;
  completed_by: Person | null; credit: string | null; evidence_count: number;
}
export interface HoldView {
  id: number; status: string; requested_by: string; request_reason: string; requested_at: string; decided_at: string | null;
  decision_reason: string; hold_start: string | null; hold_end: string | null; extended_by_seconds: number | null;
  due_before: string | null; due_after: string | null;
}
export interface OverdueReasonView {
  reason: string; submitted_at: string; review_status: string | null; admin_comment: string; reviewed_at: string | null;
  log: { kind: string; status_after: string; comment: string; at: string }[];
}
export interface Requirement {
  id: number; ref: string; title: string; department: { id: number; name: string }; vacancies: number; positions_closed: number;
  hr_owner: Person; status: "ACTIVE" | "COMPLETED" | "CANCELLED"; initiated_at: string; initiated_by: string; matrix_version: number;
  sla: SlaView; current_stage: "JD" | "INTERVIEW" | "CLOSE" | null; stages: StageView[]; cancel_reason: string; version: number;
  jd_details?: string;
  evidence?: { id: number; stage: string; filename: string; size_bytes: number; uploaded_at: string; uploaded_by: string }[];
  holds?: HoldView[];
  events?: { kind: string; actor: string; detail: Record<string, unknown>; at: string }[];
  overdue_reason?: OverdueReasonView | null;
  abilities?: { can_work: boolean; can_manage: boolean };
}
export interface Page<T> { count: number; page: number; page_size: number; results: T[] }
export interface Options { departments: { id: number; name: string }[]; hr_employees: Person[] }
export interface MatrixList { current_id: number; versions: HiringMatrix[]; can_edit: boolean }
export interface PendingHold { id: number; requirement_id: number; ref: string; title: string; requested_by: string; reason: string; requested_at: string }
