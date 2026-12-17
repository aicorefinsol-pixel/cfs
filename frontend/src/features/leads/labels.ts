import type { CallOutcome, LeadSourceCode, LeadStage } from "../../api/types";

export const LEAD_SOURCE_LABEL: Record<LeadSourceCode, string> = {
  META_ADS: "Meta Ads", GOOGLE_ADS: "Google Ads", WEBSITE: "Website", REFERRAL: "Referral",
  IAP: "IAP", WALK_IN: "Walk-in", OTHER: "Other", RM_INTERNAL_ENTRY: "RM internal entry",
};
export const LEAD_STAGE_LABEL: Record<LeadStage, string> = {
  UNASSIGNED: "Unassigned", ASSIGNED: "Assigned", CONVERTED: "Converted", CLOSED: "Closed",
};
export const RM_INACTIVE_LABEL: Record<string, string> = {
  RM_DEACTIVATED: "Assigned RM has been deactivated",
  RM_LOGIN_INACTIVE: "Assigned RM's login is inactive",
  RM_ROLE_REMOVED: "Assigned RM no longer has the RM role",
};
export const LEAD_EVENT_LABEL: Record<string, string> = {
  CREATED: "Lead created", DUPLICATE_OVERRIDE: "Duplicate phone override", DETAILS_EDITED: "Details edited",
  ASSIGNED: "Assigned", REASSIGNED: "Reassigned",
  CLOSURE_REQUESTED: "Not Interested requested", CLOSURE_APPROVED: "Closure approved", CLOSURE_REJECTED: "Closure rejected",
};
export const CALL_OUTCOME_LABEL: Record<CallOutcome, string> = {
  CONNECTED_INTERESTED: "Connected - interested", CONNECTED_NOT_INTERESTED: "Connected - not interested",
  NO_ANSWER: "No answer", BUSY_CALL_BACK: "Busy / call back", WRONG_NUMBER: "Wrong number", SWITCHED_OFF: "Switched off",
};
