/** Package 4: the quarterly Portfolio Review Completion (REPORT ONLY - never a KRA score). Every endpoint
 * answers 404 while PORTFOLIO_REVIEW_TRACKER_ENABLED is off and the screens then show nothing. The
 * percentage is a decimal STRING or null (null = N/A, never zero). */
import { api } from "../../api/apiClient";

export type CompletionStatus = "COMPLETED" | "CORRECTION_REQUIRED" | "AWAITING_ADMIN" | "IN_PROGRESS" | "NOT_STARTED";
/** What the figure of a quarter is: an open official quarter is never "finalized". */
export type QuarterStatus = "OFFICIAL_IN_PROGRESS" | "OFFICIAL_PENDING_FINALIZATION" | "OFFICIAL_FINALIZED" | "RECONSTRUCTED_INFORMATIONAL" | "OFFICIAL_EVIDENCE_INCOMPLETE" | "OFFICIAL_PARTIALLY_FINALIZED";

/** An RM / reader gets only the NUMBER of unproven clients and the reasons; `clients` (their identities) is
 * sent to an Admin only. */
export interface CompletionWarning {
  code: string; message: string; unresolved_count?: number; resolved_count?: number; reasons?: Record<string, number>;
  clients?: { client_id: number; reason: string }[];
}
export interface StoredResult {
  id: number; sequence: number; numerator: number; denominator: number; percentage: string | null;
  na_reason: string; computed_at: string; basis: "CLOSE" | "CORRECTION";
}
export interface CompletionSummary {
  numerator: number; denominator: number; completed: number; pending: number; percentage: string | null; na_reason: string;
  counted_client_ids?: number[]; is_official: boolean; evidence_complete: boolean; quarter_status: QuarterStatus;
  is_final: boolean; stored_result: StoredResult | null;
}
export interface SnapshotInfo {
  id: number; source: "SCHEDULED" | "RECONSTRUCTED"; taken_at: string; client_count: number; digest: string;
  assignment_data_status: "COMPLETE" | "UNRESOLVED"; evidence_complete?: boolean; is_official: boolean;
}
export interface QuarterWindow {
  quarter: string; quarter_start: string; window_start: string; window_end: string; state: "FUTURE" | "OPEN" | "CLOSED"; timezone: string;
}
export interface TrackerClient {
  client_id: number; client_code: string; client_name: string; status: CompletionStatus; status_label: string; note: string;
  open_review_id: number | null; open_review_status: string; approved_review_id: number | null; approved_at: string | null;
  approvals_in_quarter: number;
}
export interface AddedClient {
  client_id: number; client_code: string; client_name: string; assigned_at: string; still_assigned: boolean;
  status: CompletionStatus; status_label: string; open_review_id: number | null;
}
export interface QuarterTracker extends QuarterWindow {
  available: true; rm: { id: number; name: string }; snapshot: SnapshotInfo; summary: CompletionSummary;
  clients: TrackerClient[]; added_after_quarter_start: AddedClient[]; warnings: CompletionWarning[];
}
export interface QuarterUnavailable extends QuarterWindow {
  available: false; reason: "NOT_AVAILABLE" | "FUTURE" | "SNAPSHOT_PENDING"; message: string; rm?: { id: number; name: string };
}
export type QuarterResponse = QuarterTracker | QuarterUnavailable;
export interface RmSummaryRow { rm: { id: number; name: string }; snapshot: SnapshotInfo; summary: CompletionSummary; warnings: CompletionWarning[]; }
export type RmSummaries =
  | (QuarterWindow & { available: true; quarter_status?: QuarterStatus; rms: RmSummaryRow[]; unresolved_clients?: { client_id: number; reason: string }[] })
  | (QuarterWindow & { available: false; reason: string; message: string; rms: RmSummaryRow[] });
export interface QuarterOption { quarter: string; is_official: boolean; quarter_status: QuarterStatus; state: "FUTURE" | "OPEN" | "CLOSED"; }
export interface QuarterList { current: string; quarters: QuarterOption[]; }

const BASE = "/portfolio-review-completion";
const q = (quarter?: string) => (quarter ? { quarter } : {});
export const completionApi = {
  quarters: () => api<QuarterList>(`${BASE}/quarters/`),
  mine: (quarter?: string) => api<QuarterResponse>(`${BASE}/me/`, { query: q(quarter) }),
  rms: (quarter?: string) => api<RmSummaries>(`${BASE}/rms/`, { query: q(quarter) }),
  rm: (employeeId: number, quarter?: string) => api<QuarterResponse>(`${BASE}/rms/${employeeId}/`, { query: q(quarter) }),
};

export const STATUS_LABEL: Record<CompletionStatus, string> = {
  COMPLETED: "Approved / Completed", CORRECTION_REQUIRED: "Rejected / Correction Required", AWAITING_ADMIN: "Awaiting Admin",
  IN_PROGRESS: "In Progress", NOT_STARTED: "Not Started",
};
export const STATUS_COLOR: Record<CompletionStatus, "success" | "error" | "warning" | "info" | "default"> = {
  COMPLETED: "success", CORRECTION_REQUIRED: "error", AWAITING_ADMIN: "warning", IN_PROGRESS: "info", NOT_STARTED: "default",
};
/** "33.3333" -> "33.33%"; null -> the N/A text (zero eligible clients is N/A, never 0% or 100%). */
export function percentText(summary: Pick<CompletionSummary, "percentage" | "na_reason">): string {
  if (summary.percentage === null) return summary.na_reason === "NO_ELIGIBLE_CLIENTS" ? "N/A (no eligible clients)" : "N/A";
  return `${Number(summary.percentage).toFixed(2)}%`;
}
