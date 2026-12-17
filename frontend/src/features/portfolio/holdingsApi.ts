/** Client Portfolio Holdings (Package 2): types, the three-state contract and its validation. The
 * backend answers 404 while PORTFOLIO_BASELINE_ENABLED is off and 403 to anyone who may not read
 * holdings; amounts are exact decimal STRINGS (or null = unavailable) and are never turned into floats here. */
import { api } from "../../api/apiClient";

export type HoldingsState = "VERIFIED_HOLDINGS" | "VERIFIED_ZERO" | "BASELINE_PENDING";
export type AssetClass = "INVESTMENT" | "INSURANCE" | "LIABILITY";
export type ValueKind = "CURRENT_VALUE" | "INSURANCE_COVER" | "LOAN_OUTSTANDING" | "LOAN_SANCTIONED";
export type Provenance = "COMPLETE" | "INCOMPLETE_HISTORICAL";

/** id is null for a manually entered product (no Product Master record: code and provider are empty). */
export interface HoldingProduct { id: number | null; code: string; name: string; provider: string; plan?: string; option?: string; }
export interface HoldingRow {
  entry_id: number; position_id: number; asset_class: AssetClass; product: HoldingProduct; identifier_kind: string;
  identifier_value: string; value_kind: ValueKind; value: string | null; // null = amount unavailable, never zero
  provenance: Provenance; evidence: Record<string, unknown>[];
  entry_type?: "OPENING" | "EXECUTION"; // how the position entered the baseline; older payloads omit it
}
export interface HoldingsBaseline { snapshot_id: number; number: number; kind: string; as_of_date: string; verified_at: string; provenance: Provenance; }
export interface SipMandateRow {
  id: number; product: HoldingProduct; provider_key: string; mandate_reference: string; monthly_amount: string;
  frequency_code: string; frequency_label: string; start_date: string; end_date: string | null; source_status: string;
}
/** `liabilities` = loans OUTSTANDING only; sanctioned loans have their own total. The sanctioned fields are absent on older payloads. */
export interface HoldingsTotals {
  investments: string; liabilities: string; investments_without_amount: number; liabilities_without_amount: number;
  loans_sanctioned?: string; loans_sanctioned_without_amount?: number;
}
/** One underlying SIP commitment behind a product's cumulative monthly amount. */
export interface SipCommitment { source: "BASELINE_MANDATE" | "EXECUTED_TASK"; id: number; amount: string | null; reference: string; }
/** One product's cumulative monthly SIP. monthly_amount null = unavailable (never a partial total, never zero). */
export interface SipMonthlyRow { product: HoldingProduct; monthly_amount: string | null; commitments: SipCommitment[]; }
export interface ClientHoldings {
  state: HoldingsState; rows: HoldingRow[] | null; baseline: HoldingsBaseline | null;
  sip_mandates: SipMandateRow[] | null; totals: HoldingsTotals | null;
  /** null = baseline pending; absent on older payloads (treated as none). */
  sip_monthly?: SipMonthlyRow[] | null;
}

export class HoldingsContractError extends Error {}

const STATES: HoldingsState[] = ["VERIFIED_HOLDINGS", "VERIFIED_ZERO", "BASELINE_PENDING"];

/** The same three-state invariants the server checks. A payload that breaks them is refused so a
 * pending baseline can never be drawn as zero and an unknown state can never be drawn at all. */
export function parseHoldings(raw: unknown): ClientHoldings {
  const data = raw as Partial<ClientHoldings> | null;
  if (!data || typeof data !== "object" || !STATES.includes(data.state as HoldingsState)) {
    throw new HoldingsContractError("Unknown holdings state.");
  }
  const { state, rows, baseline } = data as ClientHoldings;
  if (state === "BASELINE_PENDING") {
    if (rows !== null || baseline !== null || (data.totals ?? null) !== null) {
      throw new HoldingsContractError("A pending baseline carries no rows, baseline or totals.");
    }
  } else if (state === "VERIFIED_ZERO") {
    if (!Array.isArray(rows) || rows.length !== 0 || !baseline) {
      throw new HoldingsContractError("A verified zero has an empty row list and its baseline.");
    }
  } else if (!Array.isArray(rows) || !baseline) {
    throw new HoldingsContractError("Verified holdings have a row list and their baseline.");
  }
  const result = data as ClientHoldings;
  if (state === "BASELINE_PENDING") return { ...result, sip_monthly: null };
  return { ...result, sip_monthly: Array.isArray(result.sip_monthly) ? result.sip_monthly : [] };
}

export const clientHoldingsApi = {
  get: async (clientId: number | string): Promise<ClientHoldings> =>
    parseHoldings(await api<unknown>(`/clients/${clientId}/holdings/`)),
};

/** Indian digit grouping on the exact STRING (no Number conversion, so no precision loss). */
export function formatMoney(value: string | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const negative = value.startsWith("-");
  const [whole, frac = ""] = (negative ? value.slice(1) : value).split(".");
  const last3 = whole.slice(-3);
  const rest = whole.slice(0, -3);
  const grouped = rest ? `${rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${last3}` : last3;
  return `${negative ? "-" : ""}₹${grouped}${frac ? `.${frac}` : ""}`;
}

/** A missing amount is shown as unavailable - never as zero. */
export const formatAmount = (value: string | null | undefined) =>
  value === null || value === undefined ? "Amount unavailable" : formatMoney(value);
