export type Outcome = "INTERESTED" | "NOT_INTERESTED" | "NO_ANSWER" | "BUSY_CALL_BACK" | "WRONG_NUMBER";

export const OUTCOME_LABEL: Record<Outcome, string> = {
  INTERESTED: "Interested",
  NOT_INTERESTED: "Not Interested",
  NO_ANSWER: "No Answer",
  BUSY_CALL_BACK: "Busy - Call Back",
  WRONG_NUMBER: "Wrong Number",
};

export interface Prospect {
  id: number; org_name: string; org_type: string; address: string; location: string; city: string;
  contact_person: string; designation: string; mobile: string; email: string; staff_strength: number | null;
  initial_remarks: string; status: "OPEN" | "INTERESTED" | "NOT_INTERESTED" | "CLOSED";
  not_interested_reason: string; next_followup_at: string | null; created_at: string; version: number;
  event_id?: number | null;
  calls?: { id: number; called_at: string; outcome: Outcome; notes: string; next_followup_at: string | null }[];
  followup_changes?: { old_at: string | null; new_at: string | null; reason: string; changed_at: string }[];
}

export interface FollowupQueues { overdue: Prospect[]; due_today: Prospect[]; upcoming: Prospect[] }

export type EventStatus =
  | "DATE_PENDING" | "DATE_CONFIRMED" | "HELD" | "HANDED_OVER" | "ROTATION_PENDING" | "ASSIGNED" | "COMPLETED" | "CANCELLED";

export interface IapEvent {
  id: number; prospect_id: number; org_name: string; org_details: string; contact_person: string;
  contact_mobile: string; contact_email: string; title: string; expected_attendees: number | null;
  event_date: string | null; start_time: string | null; end_time: string | null; venue: string; mode: string;
  hr_owner: string; status: EventStatus; status_label: string; version: number;
  min_attendees_applied: number | null; min_attendees_source: string; min_attendees_preview?: number;
  actual_date: string | null; actual_attendees: number | null; handed_over_at: string | null;
  h05_eligible: boolean | null; h05_credit: string | null; h05_deadline_at: string | null;
  month_order: number | null; revenue_share_reference: boolean;
  evidence_missing: string[]; evidence_overdue: boolean;
  cancel_reason?: string; notes?: string; session_notes?: string;
  transitions?: { action: string; from: string; to: string; reason: string; at: string }[];
  evidence?: { id: number; kind: "ATTENDANCE_SHEET" | "LEAD_LIST"; original_filename: string; size_bytes: number; sha256: string; uploaded_at: string }[];
  schedule?: { task_id: number | null; task_reference: string | null; changes: { old_date: string | null; new_date: string | null; reason: string; at: string }[] } | null;
  participants_summary?: { total: number; invalid: number; qualified: number; no_consent: number };
}

export interface DmScheduleRow {
  event_id: number; org_name: string; title: string; event_date: string; start_time: string | null;
  end_time: string | null; venue: string; hr_owner: string; task_id: number | null; task_reference: string | null;
}

export interface RotationPreview {
  event_id: number; status: EventStatus; token: string; counts: Record<string, number>;
  per_rm: { rm_id: number; rm_name: string; count: number }[];
  sequence: { sequence: number; row_no: number; name: string; kind: string; rm_id: number; rm_name: string }[];
  rows: { row_no: number; name: string; phone: string; class: string; error: string; attended: boolean; icp_fit: boolean | null; consent: boolean | null }[];
}

export interface RotationResult {
  event_id: number; status: EventStatus; committed: boolean; assigned: number; per_rm: Record<string, number>;
  rows: { sequence: number; participant: string; rm_id: number; rm_name: string; lead_id: number; created_new_lead: boolean }[];
}

export interface HrIapAccess {
  is_hr: boolean; is_dm: boolean; can_read_all: boolean; can_configure: boolean;
  dm_coordinator_id: number | null; event_based_from: string | null;
}

export interface HrIapSettings {
  dm_live: boolean; dm_coordinator_id: number | null; event_based_from: string | null;
  candidates: { id: number; name: string }[];
}

export const STATUS_LABEL: Record<EventStatus, string> = {
  DATE_PENDING: "Interested - date not confirmed",
  DATE_CONFIRMED: "Date confirmed",
  HELD: "Event held",
  HANDED_OVER: "Submitted to Digital Marketing",
  ROTATION_PENDING: "Rotation pending",
  ASSIGNED: "Leads assigned to RMs",
  COMPLETED: "Completed",
  CANCELLED: "Cancelled",
};

export const EVIDENCE_LABEL = { ATTENDANCE_SHEET: "Signed attendance sheet", LEAD_LIST: "Lead list (CSV/XLSX)" } as const;
