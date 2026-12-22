/** Labels, display helpers and client-side checks for Insurance clients, insurers and policies.
 * Every check here mirrors a server rule (client_policy_services.py) only to give an early,
 * friendly message; the server repeats every check and is the authority. */
import { ApiError } from "../../api/apiClient";
import { formatBusinessDate } from "../../components/DateTimeText";
import type {
  DuplicateInsuranceClient,
  PolicyStatus,
  PremiumFrequency,
  RenewalBucket,
  RenewalStatus,
} from "./clientPolicyApi";

export const POLICY_STATUS_LABEL: Record<PolicyStatus, string> = {
  ACTIVE: "Active",
  LAPSED: "Lapsed",
  CANCELLED: "Cancelled",
};

/** Renewal outcome of the current term (never the lifecycle status). */
export const RENEWAL_STATUS_LABEL: Record<RenewalStatus, string> = {
  PENDING: "Renewal pending",
  CONTACTED: "Contacted",
  QUOTATION_SENT: "Quotation sent",
  AWAITING_CLIENT: "Awaiting client",
  DECLINED: "Renewal declined",
  LOST: "Lost",
  NOT_APPLICABLE: "Not applicable",
  UPCOMING: "Upcoming",
  NOT_DUE: "Not due",
  RENEWED: "Renewed",
};

export const PREMIUM_FREQUENCIES: { value: PremiumFrequency; label: string }[] = [
  { value: "ANNUAL", label: "Annual" },
  { value: "HALF_YEARLY", label: "Half-yearly" },
  { value: "QUARTERLY", label: "Quarterly" },
  { value: "MONTHLY", label: "Monthly" },
  { value: "SINGLE", label: "Single" },
];

export const FREQUENCY_LABEL: Record<PremiumFrequency, string> = Object.fromEntries(
  PREMIUM_FREQUENCIES.map((f) => [f.value, f.label]),
) as Record<PremiumFrequency, string>;

export const RENEWAL_BUCKETS: { value: RenewalBucket; label: string; hint: string; attention?: boolean }[] = [
  { value: "overdue", label: "Overdue", hint: "Past the renewal date and its grace period, not yet renewed or lapsed", attention: true },
  { value: "grace", label: "In grace period", hint: "Past the renewal date, inside the grace (Life 30 days, Health 15 days)" },
  { value: "today", label: "Due today", hint: "Expires today", attention: true },
  { value: "days_1_7", label: "1–7 days", hint: "Expires in the next week" },
  { value: "days_8_15", label: "8–15 days", hint: "Expires in 8 to 15 days" },
  { value: "days_16_30", label: "16–30 days", hint: "Expires in 16 to 30 days" },
  { value: "days_30_plus", label: "30+ days", hint: "Expires after 30 days" },
];

export const CLIENT_EVENT_LABEL: Record<string, string> = {
  CREATED: "Client created",
  UPDATED: "Details updated",
  ACTIVATED: "Reactivated",
  DEACTIVATED: "Deactivated",
  PROSPECT_LINKED: "Prospect linked",
  PROSPECT_UNLINKED: "Prospect unlinked",
  BUSINESS_RECEIVED: "Business received from RM",
  IDENTITY_LINK_VERIFIED: "CRM identity link verified",
  IDENTITY_LINK_REVOKED: "CRM identity link revoked",
  LEGACY_LINK_REJECTED: "Earlier CRM link rejected",
  RM_ATTRIBUTION_CORRECTED: "RM attribution corrected",
  BUSINESS_RECEIPT_UPDATED: "Business details corrected",
  CALL_LOG_EDITED: "Call log edited", // 4 Nov 2026 (call history, D7-A: edits only)
};

export const POLICY_EVENT_LABEL: Record<string, string> = {
  CREATED: "Policy created",
  UPDATED: "Details updated",
  RENEWED: "Renewed",
  LAPSED: "Marked lapsed",
  CANCELLED: "Cancelled",
  REINSTATED: "Reinstated",
  RENEWAL_DECLINED: "Renewal declined by client",
  RENEWAL_REOPENED: "Declined renewal reopened",
  RENEWAL_DATE_SET: "Renewal date set",
};

export const FIELD_LABEL: Record<string, string> = {
  name: "Name",
  mobile: "Mobile",
  email: "Email",
  address: "Address",
  remarks: "Remarks",
  responsible_employee: "Responsible employee",
  source_prospect: "Linked prospect",
  portal_name: "Company name", // 4 Nov 2026 (D3a-A/D3b-A): label only; field unchanged
  portal_url: "Company URL",
  status: "Status",
  renewal_outcome: "Renewal outcome",
  policy_number: "Policy number",
  premium_amount: "Annual premium",
  referring_rm: "Business RM",
  received_on: "Business received on",
  company: "Insurance company",
  insurance_type: "Insurance type",
  insurance_type_details: "Custom insurance type",
  policy_details: "Policy details",
  premium_frequency: "Premium frequency",
  sum_insured: "Sum insured",
  start_date: "Start date",
  expiry_date: "Expiry date",
  // 4 Nov 2026: call log fields (CALL_LOG_EDITED history rows)
  called_at: "Call date and time",
  call_type: "Call type",
  contact_person: "Contact person",
  duration_minutes: "Duration (minutes)",
  notes: "Discussion notes",
  outcome: "Outcome",
  next_follow_up_on: "Next follow-up date",
};

// 4 Nov 2026: Insurance Client call log choices (server: InsuranceClientCall).
export const CALL_TYPE_LABEL: Record<string, string> = { INCOMING: "Incoming", OUTGOING: "Outgoing" };
export const CALL_OUTCOME_LABEL: Record<string, string> = {
  CONNECTED: "Connected", NO_ANSWER: "No answer", BUSY: "Busy",
  CALL_BACK_REQUESTED: "Call back requested", OTHER: "Other",
};

const INR = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 0, maximumFractionDigits: 2 });

/** "24000.00" -> "₹24,000" (Indian grouping); null or blank -> "—". */
export function formatAmount(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const amount = Number(value);
  return Number.isFinite(amount) ? INR.format(amount) : value;
}

/** A server business date (YYYY-MM-DD) as "31 Dec 2026"; null -> "—". */
export function formatDate(value: string | null | undefined): string {
  return value ? formatBusinessDate(value) : "—";
}

/** Whole days from `today` to `date` (both YYYY-MM-DD business dates; no time zone involved). */
export function daysBetween(today: string, date: string): number {
  return Math.round((Date.parse(`${date}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000);
}

/** "Expired 3 days ago" / "Expires today" / "Expires in 12 days", relative to the server's IST date. */
export function expiryText(today: string | undefined, expiry: string): string {
  if (!today) return formatDate(expiry);
  const days = daysBetween(today, expiry);
  if (days === 0) return "Expires today";
  if (days < 0) return `Expired ${-days} day${days === -1 ? "" : "s"} ago`;
  return `Expires in ${days} day${days === 1 ? "" : "s"}`;
}

// --- client-side checks (the server repeats every one) ---------------------------------------

const PHONE_ALLOWED = /^\+?[0-9 ()\-.]+$/;

/** Mirrors apps.leads.phone.normalize_phone: returns an error message, or null when valid. */
export function mobileError(raw: string): string | null {
  const text = raw.trim();
  if (!text) return "Enter the mobile number.";
  if (!PHONE_ALLOWED.test(text)) return "Use digits only (spaces, brackets, dashes and a leading + are allowed).";
  let digits = text.replace(/\D/g, "");
  const plus = text.startsWith("+");
  if (!plus && digits.startsWith("00")) digits = digits.slice(2);
  if (digits.length === 12 && digits.startsWith("91")) digits = digits.slice(2);
  else if (!plus && digits.length === 11 && digits.startsWith("0")) digits = digits.slice(1);
  if (digits.length < 7 || digits.length > 15) return "A phone number has 7 to 15 digits.";
  return null;
}

export function emailError(raw: string): string | null {
  const text = raw.trim();
  if (!text) return null;
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text) ? null : "Enter a valid email address.";
}

/** Portal address: blank, or https:// with a host and no username or password in it. */
export function portalUrlError(raw: string): string | null {
  const text = raw.trim();
  if (!text) return null;
  if (text.length > 500) return "At most 500 characters.";
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    return "Enter a full https:// address.";
  }
  if (url.protocol !== "https:" || !url.hostname) return "Only https:// addresses are allowed.";
  if (url.username || url.password) return "Do not put a username or password in the address.";
  return null;
}

const NUMBER_ALLOWED = /^[A-Za-z0-9 ./-]+$/;

/** Letters, digits, spaces, '.', '/' and '-' only; at least one letter or digit. */
export function policyNumberError(raw: string, required = true): string | null {
  const text = raw.trim();
  if (!text) return required ? "Enter the policy number." : null;
  if (text.length > 100) return "At most 100 characters.";
  if (!NUMBER_ALLOWED.test(text)) return "Use letters, digits, spaces, '.', '/' and '-' only.";
  if (!/[A-Za-z0-9]/.test(text)) return "Enter a valid policy number.";
  return null;
}

/** The server's comparison key: "SH/2026-0001" and "sh 2026 0001" are the same number. */
export function policyNumberKey(raw: string): string {
  return raw.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export function isIsoDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

const MONTH = /^(\d{4})-(\d{2})$/;

export function isMonth(value: string): boolean {
  const match = MONTH.exec(value);
  return !!match && Number(match[1]) >= 1900 && Number(match[2]) >= 1 && Number(match[2]) <= 12;
}

// --- API error helpers --------------------------------------------------------------------

export const isVersionConflict = (error: unknown) =>
  error instanceof ApiError && error.code === "version_conflict";

export function clientDuplicatesFrom(error: unknown): DuplicateInsuranceClient[] | null {
  if (!(error instanceof ApiError) || error.code !== "duplicate_client_found") return null;
  const rows = (error.fields as unknown as { duplicates?: DuplicateInsuranceClient[] }).duplicates;
  return Array.isArray(rows) ? rows : [];
}

/** A field message from the API error, if the server tied one to this field. */
export function serverFieldError(error: unknown, field: string): string | undefined {
  return error instanceof ApiError ? error.fields?.[field]?.join(" ") : undefined;
}

/** Names of the API's field errors that the form does not show next to a field. */
export function unplacedFieldErrors(error: unknown, shown: readonly string[]): string[] {
  if (!(error instanceof ApiError)) return [];
  return Object.entries(error.fields ?? {})
    .filter(([field]) => !shown.includes(field) && field !== "duplicates" && field !== "conflicting_policy")
    .map(([field, messages]) => `${FIELD_LABEL[field] ?? field}: ${(messages ?? []).join(" ")}`);
}

/** Responsible-employee option text (4 Nov 2026). The server offers only active Insurance-
 * department employees; a current value outside that list is kept and labelled, never dropped. */
export function responsibleOptionLabel(p: { id: number; full_name: string; is_active: boolean }, offered: { id: number }[]): string {
  if (!p.is_active) return `${p.full_name} (inactive)`;
  return offered.some((o) => o.id === p.id) ? p.full_name : `${p.full_name} (not in the Insurance department)`;
}
