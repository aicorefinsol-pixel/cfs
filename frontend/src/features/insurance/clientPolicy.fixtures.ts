/** Test data and MSW handlers for the Insurance client / insurer / policy / renewal screens. */
import { http, HttpResponse } from "msw";

import type { InsuranceOptions } from "../../api/types";
import { makeMe } from "../../test/server";
import type {
  BusinessReceiptSource, InsuranceClient, InsuranceCompany, InsuranceHistoryRow, InsurancePolicyDetail, InsurancePolicyTerm, RenewalSummary,
} from "./clientPolicyApi";

export const page = <T,>(results: T[], count = results.length) => ({ count, next: null, previous: null, results });

export const err = (status: number, code: string, message: string, fields: Record<string, unknown> = {}) =>
  HttpResponse.json({ code, message, fields }, { status });

export const OPTIONS: InsuranceOptions = {
  insurance_types: [
    { id: 11, code: "TERM_LIFE", label: "Term Life", requires_details: false },
    { id: 12, code: "HEALTH", label: "Health", requires_details: false },
  ],
  source_categories: [{ id: 21, code: "REFERRAL", label: "Client referral", requires_details: false }],
  statuses: [{ code: "NEW", label: "New" }],
};

export const PEOPLE = [{ id: 5, full_name: "Neha INS", is_active: true }];

export const COMPANY: InsuranceCompany = {
  id: 3, name: "Star Health", portal_name: "Star partner", portal_url: "https://partners.example.com",
  is_active: true, created_at: "2026-11-01T05:00:00Z", updated_at: "2026-11-01T05:00:00Z",
};

export const CLIENT: InsuranceClient = {
  id: 9, name: "Kavita Sharma", mobile: "98765 43210", email: "kavita@example.com", address: "12 MI Road, Jaipur",
  remarks: "", responsible_employee: PEOPLE[0], source_prospect: null, is_active: true, active_policy_count: 1,
  original_business_rm: null, first_business_received_on: null,
  version: 2, created_by_name: "Asha Verma", updated_by_name: "Asha Verma",
  created_at: "2026-11-01T05:00:00Z", updated_at: "2026-11-01T06:00:00Z",
};

export const CLIENT_HISTORY: InsuranceHistoryRow[] = [
  { id: 1, event_type: "CREATED", changes: { values: { name: "Kavita Sharma" } }, actor_name: "Asha Verma", created_at: "2026-11-01T05:00:00Z" },
  { id: 2, event_type: "UPDATED", changes: { fields: { address: { old: "Old address", new: "12 MI Road, Jaipur" } } },
    actor_name: "Ravi Kumar", created_at: "2026-11-01T06:00:00Z" },
];

export const TERM1: InsurancePolicyTerm = {
  id: 101, sequence: 1, policy_number: "SH/2026/0001", premium_amount: "24000.00", premium_input: "24,000",
  premium_frequency: "ANNUAL", premium_frequency_label: "Annual", sum_insured: "500000.00", sum_insured_input: "5,00,000",
  start_date: "2026-01-01", expiry_date: "2026-12-31", renewed_from: null, renewed_on: null, superseded_at: null,
  created_at: "2026-01-01T05:00:00Z",
};

export function policyWith(overrides: Partial<InsurancePolicyDetail> = {}, term: Partial<InsurancePolicyTerm> = {}): InsurancePolicyDetail {
  const current = { ...TERM1, ...term };
  return {
    id: 40, client: { id: CLIENT.id, name: CLIENT.name, mobile: CLIENT.mobile, is_active: true },
    company: { id: COMPANY.id, name: COMPANY.name, portal_name: COMPANY.portal_name, portal_url: COMPANY.portal_url, is_active: true },
    insurance_type: OPTIONS.insurance_types[1], insurance_type_details: "", insurance_type_display: "Health",
    responsible_employee: PEOPLE[0], portal_name: "", portal_url: "",
    status: "ACTIVE", status_label: "Active", current_term: current, renewal_status: "PENDING", renewal_declined: null, version: 3,
    created_at: "2026-01-01T05:00:00Z", updated_at: "2026-11-01T05:00:00Z", terms: [current], ...overrides,
  };
}

export const SUMMARY: RenewalSummary = {
  as_of: "2026-11-10", month: "2026-11",
  buckets: { overdue: 2, grace: 0, today: 1, days_1_7: 3, days_8_15: 0, days_16_30: 4, days_30_plus: 12 },
  pending_count: 22, lapsed_count: 5, declined_count: 2, renewed_count: 7,
};

export function qualified() {
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Insurance", {
    roles: ["Employee", "Insurance"],
    permissions: ["insurance.access_prospects", "tasks.assign", "tasks.create_task"],
    insurance_access: true,
  })));
}

/** The reference data every Insurance form loads. */
export function baseHandlers() {
  return [
    qualified(),
    http.get("*/api/v1/insurance/options/", () => HttpResponse.json(OPTIONS)),
    http.get("*/api/v1/insurance/responsible-options/", () => HttpResponse.json(PEOPLE)),
    http.get("*/api/v1/insurance/companies/", () => HttpResponse.json([COMPANY])),
    http.get("*/api/v1/insurance/renewals/summary/", () => HttpResponse.json(SUMMARY)),
    http.get("*/api/v1/insurance/clients/:id/business-receipts/", () => HttpResponse.json([])),
    // 4 Nov 2026: the client profile also loads its call history.
    http.get("*/api/v1/insurance/clients/:id/calls/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
  ];
}

export type Captured = { method: string; url: URL; body: Record<string, unknown> | null };

/** Records every request the handler sees, for assertions on method, query and body. */
export function capture(seen: Captured[]) {
  return async ({ request }: { request: Request }) => {
    const body = request.method === "GET" ? null : ((await request.clone().json().catch(() => null)) as Record<string, unknown> | null);
    seen.push({ method: request.method, url: new URL(request.url), body });
  };
}

/** 5 Nov 2026: a verified CRM business record as the receipt list returns it (read only). */
export const VERIFIED_SOURCE: BusinessReceiptSource = {
  id: 501, external_ref: "LIC-1", product: "Life insurance", transaction_date: "2026-11-02", status: "VERIFIED",
  amount: "2000.00", frequency: "MONTHLY", frequency_display: "Monthly", annualized_amount: "24000.00",
  verified_at: "2026-11-03T06:30:00Z", verified_by_name: "Vikram Verifier",
};
