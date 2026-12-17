from django.urls import path

from . import operational_views as o
from . import review_views as rv
from . import views as v

urlpatterns = [
    path("portfolio-updates/", v.PortfolioUpdateListView.as_view(), name="portfolio-updates"),
    path(
        "portfolio-updates/<int:pk>/",
        v.PortfolioUpdateDetailView.as_view(),
        name="portfolio-update-detail",
    ),
    path(
        "portfolio-updates/<int:pk>/unable/",
        v.PortfolioUpdateUnableView.as_view(),
        name="portfolio-update-unable",
    ),
    path(
        "portfolio-updates/<int:pk>/resume/",
        v.PortfolioUpdateResumeView.as_view(),
        name="portfolio-update-resume",
    ),
    # Package 7: the operational request / execution API (404 unless REDEMPTIONS_ENABLED)
    path("redemptions/access/", o.RedemptionAccessView.as_view(), name="redemption-access"),
    path(
        "redemptions/requests/", o.RedemptionRequestListView.as_view(), name="redemption-requests"
    ),
    path(
        "redemptions/requests/<int:pk>/",
        o.RedemptionRequestDetailView.as_view(),
        name="redemption-request-detail",
    ),
    path(
        "redemptions/requests/<int:pk>/approve/",
        o.RedemptionApproveView.as_view(),
        name="redemption-approve",
    ),
    path(
        "redemptions/requests/<int:pk>/return/",
        o.RedemptionReturnView.as_view(),
        name="redemption-return",
    ),
    path(
        "redemptions/requests/<int:pk>/reject/",
        o.RedemptionRejectView.as_view(),
        name="redemption-reject",
    ),
    path(
        "redemptions/requests/<int:pk>/resubmit/",
        o.RedemptionResubmitView.as_view(),
        name="redemption-resubmit",
    ),
    path(
        "redemptions/requests/<int:pk>/cancel/",
        o.RedemptionCancelView.as_view(),
        name="redemption-cancel",
    ),
    path(
        "redemptions/requests/<int:pk>/close/",
        o.RedemptionCloseView.as_view(),
        name="redemption-close",
    ),
    path(
        "redemptions/requests/<int:pk>/executions/",
        o.RedemptionRecordExecutionView.as_view(),
        name="redemption-record-execution",
    ),
    path(
        "redemptions/executions/",
        o.RedemptionExecutionListView.as_view(),
        name="redemption-executions",
    ),
    path(
        "redemptions/executions/<int:pk>/",
        o.RedemptionExecutionDetailView.as_view(),
        name="redemption-execution-detail",
    ),
    path(
        "redemptions/executions/<int:pk>/verify/",
        o.RedemptionVerifyView.as_view(),
        name="redemption-verify",
    ),
    path(
        "redemptions/executions/<int:pk>/reject/",
        o.RedemptionExecutionRejectView.as_view(),
        name="redemption-execution-reject",
    ),
    path(
        "redemptions/executions/<int:pk>/void/",
        o.RedemptionVoidView.as_view(),
        name="redemption-void",
    ),
    # Package 8: the redemption items a portfolio review declares (404 unless REDEMPTIONS_ENABLED)
    path(
        "redemptions/reviews/<int:review_id>/items/",
        rv.ReviewRedemptionItemsView.as_view(),
        name="review-redemption-items",
    ),
    path(
        "redemptions/reviews/<int:review_id>/declare/",
        rv.ReviewRedemptionDeclareView.as_view(),
        name="review-redemption-declare",
    ),
    path(
        "redemptions/reviews/<int:review_id>/withdraw/",
        rv.ReviewRedemptionWithdrawView.as_view(),
        name="review-redemption-withdraw",
    ),
]
