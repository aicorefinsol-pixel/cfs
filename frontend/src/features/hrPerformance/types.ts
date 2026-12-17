export type RevisionState = "DRAFT" | "SUBMITTED" | "APPROVED" | "REJECTED" | "SUPERSEDED" | "WITHDRAWN";
export type EvidenceKindValue = "ATTENDANCE_SHEET" | "LEAD_LIST" | "OTHER";

export interface HrpAccess { can_submit: boolean; can_verify: boolean; can_read_all: boolean; scoring_enabled: boolean; }
export interface HrpTotals { iap_count: number; attendees: number; qualified_leads: number; appointments: number; }
export interface HrpMonthRow {
  year: number; month: number; latest_revision_id: number | null; latest_revision_no: number | null;
  latest_state: RevisionState | ""; baseline_revision_id: number | null; baseline_totals: HrpTotals | null;
}
export interface HrpEntry {
  id: number; held_on: string; title: string; attendees: number; qualified_leads: number;
  appointments: number; notes: string; removed: boolean;
}
export interface HrpEvidence {
  id: number; entry_id: number | null; kind: EvidenceKindValue; original_filename: string; size_bytes: number;
  sha256: string; uploaded_by: string; uploaded_at: string; removed: boolean;
}
export interface HrpEvent { id: number; kind: string; actor: string; reason: string; at: string; }
export interface HrpRevisionLine { id: number; revision_no: number; state: RevisionState; submitted_at: string | null; }
export interface HrpRevision {
  id: number; employee_id: number; employee_name: string; year: number; month: number; revision_no: number;
  state: RevisionState; version: number; corrects_id: number | null; notes: string; created_at: string;
  submitted_at: string | null; submitted_by: string; is_baseline: boolean; baseline_revision_id: number | null;
  totals: HrpTotals; baseline_totals: HrpTotals | null; can_edit: boolean; can_decide: boolean;
  entries: HrpEntry[]; evidence: HrpEvidence[]; events: HrpEvent[]; revisions: HrpRevisionLine[];
}
export interface HrpQueueRow {
  id: number; employee_name: string; year: number; month: number; revision_no: number; state: RevisionState;
  is_correction: boolean; submitted_at: string | null; submitted_by: string; totals: HrpTotals;
}
export interface HrpDecisionResult { revision: HrpRevision; recalculation_state: string; recalculation_message: string; }
export interface HrpEntryInput {
  held_on: string; title: string; attendees: number; qualified_leads: number; appointments: number;
  notes?: string; expected_version?: number;
}
