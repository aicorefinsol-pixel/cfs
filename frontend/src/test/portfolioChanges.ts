/** Shared MSW fixtures for the Portfolio Package 3 tests (proposal screens, Operations pages, navigation). */
import { http, HttpResponse } from "msw";

import type {
  ActionCode, Area, CancellationInfo, CancellationItem, Escalation, ExecutionReviewItem, PortfolioAccess, PortfolioTask, ReviewChanges, Section,
} from "../features/portfolio/changesApi";
import type { ClientHoldings } from "../features/portfolio/holdingsApi";
import { server } from "./server";
import { clientHistoryHandlers } from "./clientContext";

const REDEEM: ActionCode[] = ["PARTIAL_REDEMPTION", "FULL_REDEMPTION"];
export const ACTION_LABELS = {
  PARTIAL_REDEMPTION: "Partial Redemption / Partial Exit", FULL_REDEMPTION: "Full Redemption / Full Exit", SIP_STOP: "SIP Stop / Mandate Cancellation",
};
export const AREAS: Area[] = [
  { code: "LUMP_SUM", label: "Lump Sum", asset_class: "INVESTMENT", value_bearing: true, closure: "required", actions: REDEEM },
  { code: "SIP_MONTHLY", label: "SIP (Monthly)", asset_class: "INVESTMENT", value_bearing: true, closure: "none", actions: ["SIP_STOP"] },
  { code: "INSURANCE_PREMIUM_COVER", label: "Insurance Premium / Cover", asset_class: "INSURANCE", value_bearing: true, closure: "required", actions: REDEEM },
  { code: "LOAN_SANCTIONED", label: "Loan Sanctioned", asset_class: "LIABILITY", value_bearing: false, closure: "optional", actions: [] },
  { code: "LOAN_OUTSTANDING", label: "Loan Outstanding", asset_class: "LIABILITY", value_bearing: true, closure: "required", actions: REDEEM },
];
export const access = (over: Partial<PortfolioAccess> = {}): PortfolioAccess => ({
  enabled: true, areas: AREAS, action_labels: ACTION_LABELS, can_execute: false, can_independent_review: false, can_handle_escalations: false, can_decide_cancellations: false, ...over,
});
export const NOT_FOUND = { code: "not_found", message: "Not found.", fields: {} };

const PRODUCT = { id: 3, code: "FUND_A", name: "Example Fund A", provider: "Example AMC", plan: "REGULAR", option: "GROWTH" };
export const HOLDINGS: ClientHoldings = {
  state: "VERIFIED_HOLDINGS", sip_mandates: [], sip_monthly: [], totals: { investments: "125000.00", liabilities: "75000.00", investments_without_amount: 0, liabilities_without_amount: 0,
    loans_sanctioned: "0.00", loans_sanctioned_without_amount: 0 },
  baseline: { snapshot_id: 9, number: 1, kind: "INITIAL", as_of_date: "2026-11-01", verified_at: "2026-11-02T10:00:00Z", provenance: "COMPLETE" },
  rows: [
    { entry_id: 1, position_id: 11, asset_class: "INVESTMENT", product: PRODUCT, identifier_kind: "FOLIO", identifier_value: "F-1001",
      value_kind: "CURRENT_VALUE", value: "125000.00", provenance: "COMPLETE", evidence: [] },
    { entry_id: 2, position_id: 12, asset_class: "INSURANCE", product: { ...PRODUCT, id: 5, name: "Term Cover Plan" }, identifier_kind: "POLICY",
      identifier_value: "P-77", value_kind: "INSURANCE_COVER", value: "5000000.00", provenance: "COMPLETE", evidence: [] },
    { entry_id: 3, position_id: 13, asset_class: "LIABILITY", product: { ...PRODUCT, id: 6, name: "Home Loan" }, identifier_kind: "LOAN",
      identifier_value: "L-1", value_kind: "LOAN_OUTSTANDING", value: "75000.00", provenance: "COMPLETE", evidence: [] },
  ],
};

/** A client with two active SIP commitments behind one product (one amount unavailable) and one on another. */
export const SIP_HOLDINGS: ClientHoldings = {
  ...HOLDINGS,
  sip_monthly: [
    { product: PRODUCT, monthly_amount: null, commitments: [
      { source: "BASELINE_MANDATE", id: 21, amount: "5000.00", reference: "UMRN-1" }, { source: "EXECUTED_TASK", id: 8, amount: null, reference: "" }] },
    { product: { ...PRODUCT, id: 9, name: "Example Fund B" }, monthly_amount: "2000.00", commitments: [{ source: "EXECUTED_TASK", id: 9, amount: "2000.00", reference: "" }] },
  ],
};

export const SECTION: Section = {
  id: 31, area: "LUMP_SUM", area_label: "Lump Sum", existing: { position_id: 11, product_name: "Example Fund A", identifier_label: "Folio F-1001", amount: "125000.00" },
  product: { id: 3, name: "Example Fund A", provider: "Example AMC" }, manual_product_name: "", product_display: "Example Fund A — Example AMC",
  category: { id: 1, name: "Mutual Fund" }, amount: null, reason: "Rebalance into equity", evidence_reference: "CAS Nov",
  action: "", action_label: "", stop_target: null,
};

export const changes = (over: Partial<ReviewChanges> = {}): ReviewChanges => ({
  review_id: 5, client_id: 1, status: "DRAFT", review_version: 4,
  current_revision: { number: 1, status: "DRAFT", version: 2, confirms_no_change: false, notes: "", sections: [] },
  history: [], capabilities: { can_edit: true, can_submit: true, can_revise: false, can_accept_all: false, can_reject_all: false }, tasks: [], ...over,
});

export const task = (over: Partial<PortfolioTask> = {}): PortfolioTask => ({
  id: 7, review_id: 5, client: { id: 1, name: "Asha Verma", client_code: "CFS-00001" }, area: "LUMP_SUM", area_label: "Lump Sum",
  existing: SECTION.existing, product_display: "Example Fund A — Example AMC", category: { id: 1, name: "Mutual Fund" }, amount: null,
  reason: "Rebalance into equity", evidence_reference: "CAS Nov", action: "", action_label: "", stop_target: null, status: "PENDING", version: 3, created_at: "2026-11-14T10:00:00Z", can_execute: true,
  execution: null, review: null, escalation: null, mandate_tasks: [], events: [], retry_of: null, retried_by: [], cancellation: null, can_request_cancellation: false, ...over,
});
export const cancellationInfo = (over: Partial<CancellationInfo> = {}): CancellationInfo => ({
  id: 12, status: "PENDING", reason: "Client withdrew the instruction", requested_by_name: "Olive Ops", requested_at: "2026-11-15T09:00:00Z",
  decided_by_name: null, decided_at: null, decision_note: "", version: 1, can_decide: true, ...over,
});
export const cancellationItem = (over: Partial<CancellationItem> = {}): CancellationItem => ({
  ...cancellationInfo(), task: { id: 7, review_id: 5, client: { id: 1, name: "Asha Verma", client_code: "CFS-00001" }, area_label: "Lump Sum",
    action_label: "", product_display: "Example Fund A — Example AMC", status: "PENDING" }, ...over,
});
export const reviewItem = (over: Partial<ExecutionReviewItem> = {}): ExecutionReviewItem => ({
  id: 21, status: "PENDING", version: 1, can_review: true,
  task: task({
    status: "EXECUTED", can_execute: false,
    execution: { executed_by_name: "Olive Ops", executed_at: "2026-11-15T10:00:00Z", execution_date: "2026-11-15", closure: "FULL", executed_amount: null,
      identifier_kind: "FOLIO", identifier_value: "F-9", evidence_reference: "Confirmation", remarks: "" },
    review: { id: 21, status: "PENDING", reviewer_name: null, reviewed_at: null, remarks: "", version: 1, can_review: true },
    escalation: { id: 4, status: "OPEN" },
  }),
  ...over,
});
export const escalation = (over: Partial<Escalation> = {}): Escalation => ({
  id: 4, status: "OPEN", reason_code: "REVIEW_EXCEPTION", review_id: 5, task_id: 7, client: { id: 1, name: "Asha Verma", client_code: "CFS-00001" },
  opened_at: "2026-11-15T10:00:00Z", resolved_by_name: null, resolved_at: null, resolution_note: "", version: 1, eligible_admin_exists: true, can_resolve: true, ...over,
});

export type Write = { method: string; path: string; body: unknown };

/** The access answer plus the endpoints every proposal screen reads. Returns the recorded writes. */
export function serveProposal(opts: { access?: PortfolioAccess | "off"; payload?: ReviewChanges; response?: () => Response } = {}) {
  const writes: Write[] = [];
  const productQueries: string[] = [];
  server.use(
    http.get("*/api/v1/portfolio-reviews/access/", () => (opts.access === "off" ? HttpResponse.json(NOT_FOUND, { status: 404 }) : HttpResponse.json(opts.access ?? access()))),
    http.get("*/api/v1/portfolio-reviews/categories/", () => HttpResponse.json([{ id: 1, code: "MF", name: "Mutual Fund" }, { id: 2, code: "TERM", name: "Term Insurance" }])),
    http.get("*/api/v1/portfolio-reviews/products/", ({ request }) => {
      productQueries.push(new URL(request.url).searchParams.get("q") ?? "");
      return HttpResponse.json([{ id: 3, code: "FUND_A", name: "Example Fund A", provider: "Example AMC", category: { id: 1, code: "MF", name: "Mutual Fund" } }]);
    }),
    http.get("*/api/v1/portfolio-reviews/:id/changes/", () => HttpResponse.json(opts.payload ?? changes())),
    http.get("*/api/v1/clients/1/holdings/", () => HttpResponse.json(HOLDINGS)),
    ...clientHistoryHandlers(),
    http.all("*/api/v1/portfolio-reviews/:id/*", async ({ request }) => {
      const url = new URL(request.url);
      if (request.method === "GET") return undefined;
      writes.push({ method: request.method, path: url.pathname.replace("/api/v1/portfolio-reviews/5", ""), body: await request.json() });
      return opts.response ? opts.response() : HttpResponse.json(opts.payload ?? changes());
    }),
  );
  return { writes, productQueries };
}
