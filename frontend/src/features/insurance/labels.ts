import type { ProspectStatus } from "../../api/types";

export const PROSPECT_STATUS_LABEL: Record<ProspectStatus, string> = {
  NEW: "New",
  CONTACTED: "Contacted",
  INTERESTED: "Interested",
  QUOTED: "Quoted",
  CONVERTED: "Converted",
  NOT_INTERESTED: "Not Interested",
  ON_HOLD: "On Hold",
};

export const PROSPECT_FIELD_LABEL: Record<string, string> = {
  name: "Prospect name",
  insurance_type: "Insurance type",
  insurance_type_details: "Insurance type details",
  source_category: "Sourced by",
  source_details: "Source details",
  estimated_premium: "Estimated premium",
  estimated_premium_input: "Premium as entered",
  initial_remarks: "Initial remarks",
  status: "Status",
  responsible_employee: "Responsible employee",
};

const INR = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 0, maximumFractionDigits: 2 });

/** "25000.00" -> "₹25,000"; null -> "—". Indian digit grouping. */
export function formatPremium(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const amount = Number(value);
  return Number.isFinite(amount) ? INR.format(amount) : value;
}

/** Exactly the server rule (backend/apps/insurance/premium.py): optional rupee sign / Rs / Rs. /
 * INR prefix and spaces, then ASCII digits written plain (25000), Western (123,456.78: groups of 3)
 * or Indian (1,23,456.78: last group 3, earlier groups 2), with at most two decimals. Everything
 * else (words, "25k", signs, exponents, inner spaces, "123,45", "1,2,3") is refused. */
const PREFIX = /^(?:\u20b9|[Rr][Ss]\.?|[Ii][Nn][Rr]) */;
const DECIMALS = "(?:\\.[0-9]{1,2})?";
const PLAIN = new RegExp(`^[0-9]+${DECIMALS}$`);
const WESTERN = new RegExp(`^[0-9]{1,3}(?:,[0-9]{3})+${DECIMALS}$`);
const INDIAN = new RegExp(`^[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3}${DECIMALS}$`);
const MAX_INPUT = 64;
const MAX_VALUE = 999999999999.99;

export function premiumLooksValid(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return true;
  if (trimmed.length > MAX_INPUT) return false;
  const body = trimmed.replace(PREFIX, "");
  if (![PLAIN, WESTERN, INDIAN].some((re) => re.test(body))) return false;
  return Number(body.replace(/,/g, "")) <= MAX_VALUE;
}
