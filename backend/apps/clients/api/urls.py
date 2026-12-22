from django.urls import path

from . import views as v

urlpatterns = [
    path("clients/", v.ClientListView.as_view(), name="client-list"),
    path("clients/add-access/", v.ClientAddAccessView.as_view(), name="client-add-access"),
    path("clients/intake/", v.ClientIntakeView.as_view(), name="client-intake"),
    path("clients/choices/", v.ChoiceListView.as_view(), name="client-choices"),
    path("clients/choices/<int:pk>/", v.ChoiceDetailView.as_view(), name="client-choice-detail"),
    path("clients/reviews/queue/", v.ReviewQueueView.as_view(), name="client-review-queue"),
    path("clients/review-schedule/", v.ReviewScheduleView.as_view(), name="client-review-schedule"),
    path(
        "clients/reviews/<int:pk>/submit/",
        v.ReviewSubmitView.as_view(),
        name="client-review-submit",
    ),
    path(
        "clients/reviews/<int:pk>/submit-summary/",
        v.ReviewSummarySubmitView.as_view(),
        name="client-review-submit-summary",
    ),
    path(
        "clients/reviews/<int:pk>/summaries/<int:summary_id>/attachment/",
        v.ReviewSummaryDownloadView.as_view(),
        name="client-review-summary-attachment",
    ),
    path(
        "clients/reviews/<int:pk>/decide/",
        v.ReviewDecideView.as_view(),
        name="client-review-decide",
    ),
    # Release B (30 Oct 2026): the proposal workflow.
    path("clients/reviews/<int:pk>/", v.ReviewDetailView.as_view(), name="client-review-detail"),
    path(
        "clients/reviews/<int:pk>/draft/", v.ReviewDraftView.as_view(), name="client-review-draft"
    ),
    path(
        "clients/reviews/<int:pk>/revise/",
        v.ReviewReviseView.as_view(),
        name="client-review-revise",
    ),
    path(
        "clients/reviews/<int:pk>/recommend/",
        v.ReviewRecommendView.as_view(),
        name="client-review-recommend",
    ),
    path(
        "clients/reviews/<int:pk>/return/",
        v.ReviewReturnView.as_view(),
        name="client-review-return",
    ),
    path("clients/<int:pk>/", v.ClientDetailView.as_view(), name="client-detail"),
    path("clients/<int:pk>/reassign/", v.ClientReassignView.as_view(), name="client-reassign"),
    path(
        "clients/<int:pk>/deactivate/", v.ClientDeactivateView.as_view(), name="client-deactivate"
    ),
    path(
        "clients/<int:pk>/reactivate/", v.ClientReactivateView.as_view(), name="client-reactivate"
    ),
    path("clients/<int:pk>/kyc/", v.ClientKycView.as_view(), name="client-kyc"),
    path("clients/<int:pk>/history/", v.ClientHistoryView.as_view(), name="client-history"),
    path("clients/<int:pk>/portfolio/", v.PortfolioView.as_view(), name="client-portfolio"),
    path(
        "clients/<int:pk>/portfolio/changes/",
        v.PortfolioChangesView.as_view(),
        name="client-portfolio-changes",
    ),
    path(
        "clients/<int:pk>/portfolio/<str:metric>/",
        v.PortfolioMetricView.as_view(),
        name="client-portfolio-metric",
    ),
    path("clients/<int:pk>/reviews/", v.ClientReviewListView.as_view(), name="client-reviews"),
    path(
        "my-leads/<int:pk>/convert-prefill/",
        v.ConvertPrefillView.as_view(),
        name="my-lead-convert-prefill",
    ),
    path("my-leads/<int:pk>/convert/", v.ConvertView.as_view(), name="my-lead-convert"),
    path(
        "leads/<int:pk>/duplicate-mobile-override/",
        v.MobileOverrideView.as_view(),
        name="lead-mobile-override",
    ),
]
