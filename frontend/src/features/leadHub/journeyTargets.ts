/** Where each guided action's REAL form lives. The journey only points at existing forms; it holds no form logic.
 * "workflow" = LeadWorkspacePage (/business-leads/:id), "work" = ProspectWorkspacePage (/business-leads/:id/work). */
export interface JourneyTarget { page: "workflow" | "work"; anchor: string }

export const JOURNEY_TARGETS: Record<string, JourneyTarget> = {
  // calls, stage, assignment and evidence belong to the lead's working area
  log_call: { page: "work", anchor: "calls-form" },
  stage: { page: "work", anchor: "stage-form" },
  evidence: { page: "work", anchor: "evidence-form" },
  assign: { page: "work", anchor: "assignment-form" },
  // Insurance
  ins_quotation: { page: "workflow", anchor: "action-quotations" },
  ins_decision: { page: "workflow", anchor: "action-quotation-decision" },
  ins_payment_link: { page: "workflow", anchor: "action-payment-link" },
  ins_payment: { page: "workflow", anchor: "action-payment" },
  // RM-first
  rm_propose: { page: "workflow", anchor: "action-proposals" },
  rm_goal_planning: { page: "workflow", anchor: "action-rm-goal-planning" },
  rm_select_product: { page: "workflow", anchor: "action-rm-select-product" },
  // one response form per proposal, so the button can never open the other product's form
  rm_respond_SIP: { page: "workflow", anchor: "action-rm-respond-SIP" },
  rm_respond_LUMPSUM: { page: "workflow", anchor: "action-rm-respond-LUMPSUM" },
  // Operations
  ops_kyc: { page: "workflow", anchor: "action-ops-kyc" },
  ops_documents: { page: "workflow", anchor: "action-ops-documents-done" },
  ops_onboard: { page: "workflow", anchor: "action-ops-onboard" },
  ops_purchase_link: { page: "workflow", anchor: "action-ops-purchase-link" },
  ops_outcome: { page: "workflow", anchor: "action-ops-outcome" },
  // Loan P4 (LoanPanel)
  loan_checklist: { page: "workflow", anchor: "action-loan-checklist" },
  loan_chase: { page: "workflow", anchor: "action-loan-chase" },
  loan_inform_rm: { page: "workflow", anchor: "action-loan-inform-rm" },
  loan_rm_documents: { page: "workflow", anchor: "action-loan-rm-documents" },
  loan_complete: { page: "workflow", anchor: "action-loan-complete" },
};

export const journeyLink = (action: string, leadId: number) => {
  const t = JOURNEY_TARGETS[action];
  if (!t) return null;
  return { pathname: t.page === "work" ? `/business-leads/${leadId}/work` : `/business-leads/${leadId}`, hash: `#${t.anchor}` };
};
