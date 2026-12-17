import type { RevisionState } from "./types";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export const monthLabel = (year: number, month: number) => `${MONTHS[month - 1] ?? "?"} ${year}`;

export const STATE_LABEL: Record<RevisionState, string> = {
  DRAFT: "Draft",
  SUBMITTED: "Waiting for Admin",
  APPROVED: "Approved",
  REJECTED: "Rejected",
  SUPERSEDED: "Replaced by a later approval",
  WITHDRAWN: "Withdrawn",
};

export const stateColor = (state: RevisionState): "default" | "info" | "success" | "error" | "warning" =>
  state === "APPROVED" ? "success" : state === "REJECTED" ? "error" : state === "SUBMITTED" ? "info" : state === "DRAFT" ? "warning" : "default";

export const EVENT_LABEL: Record<string, string> = {
  CREATED: "Draft created", SUBMITTED: "Submitted for Admin", APPROVED: "Approved", REJECTED: "Rejected",
  WITHDRAWN: "Draft withdrawn", SUPERSEDED: "Replaced by a later approval",
};

/** Average attendees per IAP for display only (the scoring metric is computed on the server). */
export function averageAttendees(attendees: number, iaps: number): string {
  return iaps > 0 ? (attendees / iaps).toFixed(1) : "—";
}

/** Appointments / qualified leads as a percentage, for display only. */
export function leadToAppointment(appointments: number, leads: number): string {
  return leads > 0 ? `${((appointments / leads) * 100).toFixed(1)}%` : "—";
}

export const fileSize = (bytes: number) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
