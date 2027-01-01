from django.urls import path

from . import follow_up_panel_views as fp
from . import lead_views as lv
from . import rm_workspace_views as rw
from . import views as v

urlpatterns = [
    path(
        "rm-workspace/follow-ups/",
        rw.RmWorkspaceFollowUpsView.as_view(),
        name="rm-workspace-followups",
    ),
    path(
        "sourcing/follow-up-panel/",
        fp.FollowUpPanelView.as_view(),
        name="sourcing-follow-up-panel",
    ),
    path("sourcing/prospects/", v.ProspectListCreateView.as_view(), name="sourcing-prospects"),
    path("sourcing/prospects/<int:pk>/", v.ProspectDetailView.as_view(), name="sourcing-prospect"),
    path(
        "sourcing/prospects/<int:pk>/events/",
        v.ProspectEventsView.as_view(),
        name="sourcing-events",
    ),
    path("sourcing/prospects/<int:pk>/assign/", v.AssignView.as_view(), name="sourcing-assign"),
    path("sourcing/prospects/<int:pk>/status/", v.StatusView.as_view(), name="sourcing-status"),
    path(
        "sourcing/prospects/<int:pk>/activity/", v.ActivityView.as_view(), name="sourcing-activity"
    ),
    path(
        "sourcing/prospects/<int:pk>/link-transaction/",
        v.LinkTransactionView.as_view(),
        name="sourcing-link",
    ),
    path(
        "sourcing/prospects/<int:pk>/transaction-candidates/",
        v.TransactionCandidatesView.as_view(),
        name="sourcing-candidates",
    ),
    path(
        "sourcing/insurance-types/",
        v.InsuranceTypeOptionsView.as_view(),
        name="sourcing-insurance-types",
    ),
    path("sourcing/targets/", v.TargetsView.as_view(), name="sourcing-targets"),
    path("sourcing/quarters/finalize/", v.FinalizeQuarterView.as_view(), name="sourcing-finalize"),
    path(
        "sourcing/credits/<int:pk>/correct/",
        v.CorrectCreditView.as_view(),
        name="sourcing-credit-correct",
    ),
    # interactive workflow
    path("sourcing/stages/", v.StagesView.as_view(), name="sourcing-stages"),
    path(
        "sourcing/relationship-managers/", v.RelationshipManagersView.as_view(), name="sourcing-rms"
    ),
    path(
        "sourcing/prospects/<int:pk>/workspace/",
        v.WorkspaceView.as_view(),
        name="sourcing-workspace",
    ),
    path("sourcing/prospects/<int:pk>/stage/", v.StageView.as_view(), name="sourcing-stage"),
    path(
        "sourcing/prospects/<int:pk>/contacts/", v.ContactView.as_view(), name="sourcing-contacts"
    ),
    path(
        "sourcing/prospects/<int:pk>/followups/",
        v.FollowUpCreateView.as_view(),
        name="sourcing-followups",
    ),
    path(
        "sourcing/prospects/<int:pk>/documents/",
        v.DocumentView.as_view(),
        name="sourcing-documents",
    ),
    path(
        "sourcing/prospects/<int:pk>/client-owner/",
        v.ClientOwnerView.as_view(),
        name="sourcing-client-owner",
    ),
    path(
        "sourcing/prospects/<int:pk>/not-interested/",
        v.NotInterestedView.as_view(),
        name="sourcing-not-interested",
    ),
    path("sourcing/prospects/<int:pk>/reopen/", v.ReopenView.as_view(), name="sourcing-reopen"),
    path(
        "sourcing/prospects/<int:pk>/evidence/", v.EvidenceView.as_view(), name="sourcing-evidence"
    ),
    path("sourcing/prospects/<int:pk>/reverse/", v.ReverseView.as_view(), name="sourcing-reverse"),
    path("sourcing/followups/<int:pk>/", v.FollowUpDetailView.as_view(), name="sourcing-followup"),
    path(
        "sourcing/followups/<int:pk>/complete/",
        v.FollowUpCompleteView.as_view(),
        name="sourcing-followup-complete",
    ),
    path(
        "sourcing/followups/<int:pk>/reschedule/",
        v.FollowUpRescheduleView.as_view(),
        name="sourcing-followup-reschedule",
    ),
    path(
        "sourcing/followups/<int:pk>/cancel/",
        v.FollowUpCancelView.as_view(),
        name="sourcing-followup-cancel",
    ),
    path("sourcing/admin/dashboard/", v.AdminDashboardView.as_view(), name="sourcing-dashboard"),
    path(
        "sourcing/admin/prospects/", v.AdminProspectsView.as_view(), name="sourcing-admin-prospects"
    ),
    # Unified Leads
    path("lead-management/", lv.LeadListView.as_view(), name="leads-list"),
    path("lead-management/rm-options/", lv.LeadRmOptionsView.as_view(), name="leads-rm-options"),
    path(
        "lead-management/client-match/", lv.LeadClientMatchView.as_view(), name="leads-client-match"
    ),
    path(
        "lead-management/by-insurance-prospect/<int:pk>/",
        lv.LeadByInsuranceProspectView.as_view(),
        name="leads-by-insurance-prospect",
    ),
    path("lead-management/loan/pipeline/", lv.LoanPipelineView.as_view(), name="loan-pipeline"),
    path("lead-management/loan/reviews/", lv.LoanReviewView.as_view(), name="loan-review"),
    path(
        "lead-management/<int:pk>/loan/checklist/",
        lv.LoanChecklistView.as_view(),
        name="loan-checklist",
    ),
    path("lead-management/<int:pk>/loan/chase/", lv.LoanChaseView.as_view(), name="loan-chase"),
    path(
        "lead-management/<int:pk>/loan/inform-rm/",
        lv.LoanInformRmView.as_view(),
        name="loan-inform-rm",
    ),
    path(
        "lead-management/<int:pk>/loan/rm-documents/",
        lv.LoanRmDocsView.as_view(),
        name="loan-rm-docs",
    ),
    path(
        "lead-management/<int:pk>/loan/complete/",
        lv.LoanCompleteView.as_view(),
        name="loan-complete",
    ),
    path(
        "lead-management/<int:pk>/loan/reassign-rm/",
        lv.LoanReassignRmView.as_view(),
        name="loan-reassign-rm",
    ),
    path("lead-management/contribution/", lv.ContributionView.as_view(), name="leads-contribution"),
    path("lead-management/overdue/", lv.OverdueReportView.as_view(), name="leads-overdue"),
    path(
        "lead-management/sla/<int:sla_id>/reason/",
        lv.OverdueReasonView.as_view(),
        name="leads-sla-reason",
    ),
    path(
        "lead-management/sla/<int:sla_id>/case/",
        lv.OverdueCaseView.as_view(),
        name="leads-sla-case",
    ),
    path(
        "lead-management/sla/<int:sla_id>/review/",
        lv.OverdueReviewView.as_view(),
        name="leads-sla-review",
    ),
    path(
        "lead-management/sla/<int:sla_id>/respond/",
        lv.OverdueResponseView.as_view(),
        name="leads-sla-respond",
    ),
    path(
        "lead-management/<int:pk>/quotations/", lv.QuotationView.as_view(), name="leads-quotation"
    ),
    path(
        "lead-management/<int:pk>/quotations/<int:quotation_id>/attachment/",
        lv.QuotationAttachmentDownloadView.as_view(),
        name="leads-quotation-attachment",
    ),
    path(
        "lead-management/<int:pk>/quotation-decision/",
        lv.QuotationDecisionView.as_view(),
        name="leads-quotation-decision",
    ),
    path(
        "lead-management/<int:pk>/payment-link/",
        lv.PaymentLinkView.as_view(),
        name="leads-payment-link",
    ),
    path(
        "lead-management/<int:pk>/payment/", lv.PaymentConfirmView.as_view(), name="leads-payment"
    ),
    path("lead-management/<int:pk>/proposals/", lv.ProposalView.as_view(), name="leads-proposal"),
    path(
        "lead-management/<int:pk>/proposals/<int:proposal_id>/response/",
        lv.ProposalResponseView.as_view(),
        name="leads-proposal-response",
    ),
    path(
        "lead-management/<int:pk>/rm/goal-planning/",
        lv.GoalPlanningView.as_view(),
        name="leads-rm-goal-planning",
    ),
    path(
        "lead-management/<int:pk>/rm/select-product/",
        lv.SelectProductView.as_view(),
        name="leads-rm-select-product",
    ),
    path("lead-management/<int:pk>/ops/kyc/", lv.OpsKycView.as_view(), name="leads-ops-kyc"),
    path(
        "lead-management/<int:pk>/ops/collect-from-rm/",
        lv.OpsCollectFromRmView.as_view(),
        name="leads-ops-collect-rm",
    ),
    path(
        "lead-management/<int:pk>/ops/rm-documents/<int:attachment_id>/download/",
        lv.RmDocumentFileDownloadView.as_view(),
        name="leads-ops-rm-doc-download",
    ),
    path(
        "lead-management/<int:pk>/reassign-rm/",
        lv.ReassignRmView.as_view(),
        name="leads-reassign-rm",
    ),
    path(
        "lead-management/<int:pk>/ops/documents-done/",
        lv.OpsDocumentsDoneView.as_view(),
        name="leads-ops-docs",
    ),
    path(
        "lead-management/<int:pk>/ops/onboard/",
        lv.OpsOnboardView.as_view(),
        name="leads-ops-onboard",
    ),
    path(
        "lead-management/<int:pk>/ops/purchase-link/",
        lv.OpsPurchaseLinkView.as_view(),
        name="leads-ops-link",
    ),
    path(
        "lead-management/<int:pk>/ops/outcome/",
        lv.OpsOutcomeView.as_view(),
        name="leads-ops-outcome",
    ),
    # Loan Client List (Loan department)
    path("loan-clients/", v.LoanClientListView.as_view(), name="loan-clients"),
    path("loan-clients/<int:pk>/", v.LoanClientDetailView.as_view(), name="loan-client"),
    path(
        "loan-clients/<int:pk>/status/", v.LoanClientStatusView.as_view(), name="loan-client-status"
    ),
    path("loan-clients/<int:pk>/owner/", v.LoanClientOwnerView.as_view(), name="loan-client-owner"),
    path("loan-clients/<int:pk>/note/", v.LoanClientNoteView.as_view(), name="loan-client-note"),
]
