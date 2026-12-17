from django.urls import path

from . import views as v

urlpatterns = [
    path("hr-hiring/access/", v.AccessView.as_view(), name="hrh-access"),
    path("hr-hiring/options/", v.OptionsView.as_view(), name="hrh-options"),
    path("hr-hiring/matrix/", v.MatrixView.as_view(), name="hrh-matrix"),
    path("hr-hiring/requirements/", v.RequirementListView.as_view(), name="hrh-requirements"),
    path(
        "hr-hiring/requirements/<int:pk>/",
        v.RequirementDetailView.as_view(),
        name="hrh-requirement",
    ),
    path(
        "hr-hiring/requirements/<int:pk>/evidence/",
        v.EvidenceUploadView.as_view(),
        name="hrh-evidence-upload",
    ),
    path(
        "hr-hiring/evidence/<int:pk>/download/",
        v.EvidenceDownloadView.as_view(),
        name="hrh-evidence-download",
    ),
    path(
        "hr-hiring/requirements/<int:pk>/stages/<str:stage>/complete/",
        v.StageCompleteView.as_view(),
        name="hrh-stage",
    ),
    path(
        "hr-hiring/requirements/<int:pk>/progress/", v.ProgressView.as_view(), name="hrh-progress"
    ),
    path("hr-hiring/requirements/<int:pk>/close/", v.CloseView.as_view(), name="hrh-close"),
    path(
        "hr-hiring/requirements/<int:pk>/reassign/", v.ReassignView.as_view(), name="hrh-reassign"
    ),
    path("hr-hiring/requirements/<int:pk>/cancel/", v.CancelView.as_view(), name="hrh-cancel"),
    path(
        "hr-hiring/requirements/<int:pk>/hold-request/",
        v.HoldRequestView.as_view(),
        name="hrh-hold-request",
    ),
    path(
        "hr-hiring/requirements/<int:pk>/overdue-reason/",
        v.OverdueReasonView.as_view(),
        name="hrh-overdue-reason",
    ),
    path(
        "hr-hiring/requirements/<int:pk>/review-response/",
        v.ReviewResponseView.as_view(),
        name="hrh-review-response",
    ),
    path("hr-hiring/holds/", v.HolderListView.as_view(), name="hrh-holds"),
    path("hr-hiring/holds/<int:pk>/decide/", v.HoldDecideView.as_view(), name="hrh-hold-decide"),
    path("hr-hiring/holds/<int:pk>/end/", v.HoldEndView.as_view(), name="hrh-hold-end"),
    path("reason-review/", v.ReviewQueueView.as_view(), name="reason-review-queue"),
    path("reason-review/<str:ref>/", v.ReviewCaseView.as_view(), name="reason-review-case"),
    path(
        "reason-review/<str:ref>/review/", v.ReviewActionView.as_view(), name="reason-review-action"
    ),
]
