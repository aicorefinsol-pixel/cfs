from django.urls import path

from . import views as v

urlpatterns = [
    path("verification-rules/", v.VerificationRuleListView.as_view(), name="verification-rules"),
    path(
        "verification-rules/history/",
        v.VerificationHistoryView.as_view(),
        name="verification-rules-history",
    ),
    path(
        "verification-rules/assignments/<int:pk>/remove/",
        v.VerificationAssignmentRemoveView.as_view(),
        name="verification-assignment-remove",
    ),
    path(
        "verification-rules/<str:category>/",
        v.VerificationRuleDetailView.as_view(),
        name="verification-rule",
    ),
    path(
        "verification-rules/<str:category>/candidates/",
        v.VerificationCandidatesView.as_view(),
        name="verification-rule-candidates",
    ),
    path(
        "verification-rules/<str:category>/assignments/",
        v.VerificationAssignmentCreateView.as_view(),
        name="verification-rule-assignments",
    ),
]
