import type { StatusTone } from "../../components/StatusChip";
import type { ExecutionStatus, RequestSource, RequestStatus } from "./api";

export const REQUEST_STATUS_LABEL: Record<RequestStatus, string> = {
  SUBMITTED: "Awaiting approval", RETURNED: "Returned for correction", APPROVED: "Approved",
  REJECTED: "Rejected", CANCELLED: "Cancelled", CLOSED: "Closed",
};
export const REQUEST_STATUS_TONE: Record<RequestStatus, StatusTone> = {
  SUBMITTED: "warning", RETURNED: "info", APPROVED: "success", REJECTED: "error", CANCELLED: "neutral", CLOSED: "neutral",
};
export const EXECUTION_STATUS_LABEL: Record<ExecutionStatus, string> = {
  RECORDED: "Awaiting verification", VERIFIED: "Verified", REJECTED: "Rejected", VOIDED: "Voided after verification",
};
export const EXECUTION_STATUS_TONE: Record<ExecutionStatus, StatusTone> = {
  RECORDED: "warning", VERIFIED: "success", REJECTED: "error", VOIDED: "neutral",
};
export const SOURCE_LABEL: Record<RequestSource, string> = {
  RM_REQUEST: "Requested by the relationship manager", OPS_ON_BEHALF: "Recorded by Operations for the client",
  OPS_RECORDED_EXECUTED: "Already executed externally (prior authorization)",
};
export const PRODUCT_LABEL: Record<string, string> = {
  LUMPSUM_MF: "Lumpsum mutual fund", PMS: "PMS", AIF: "AIF", BONDS: "Bonds",
};
export const PRODUCTS = Object.keys(PRODUCT_LABEL);

const EVENT_LABEL: Record<string, string> = {
  "redemption.submitted": "Request submitted", "redemption.resubmitted": "Request resubmitted",
  "redemption.approved": "Approved", "redemption.returned": "Returned for correction",
  "redemption.rejected": "Rejected", "redemption.cancelled": "Cancelled", "redemption.closed": "Closed",
  "redemption.execution_recorded": "Execution recorded", "redemption.execution_verified": "Execution verified",
  "redemption.execution_rejected": "Execution rejected", "redemption.execution_voided": "Execution voided",
  "redemption.exception_noted": "Second role noted",
};
export const eventLabel = (action: string) => EVENT_LABEL[action] ?? action;

export const EXCEPTION_LABEL: Record<string, string> = {
  INITIATOR_APPROVER: "Same person initiated and approved", APPROVER_VERIFIER: "Same person approved and verified",
  RECORDER_VERIFIER: "Same person recorded and verified", VERIFIER_VOIDER: "Same person verified and voided",
};

export const inr = (v: number | string | null | undefined) =>
  v === null || v === undefined ? "—" : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
