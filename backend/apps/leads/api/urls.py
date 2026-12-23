from django.urls import path

from . import marketing_views as m
from . import rm_views as r

urlpatterns = [
    path("leads/", m.LeadListCreateView.as_view(), name="lead-list"),
    path("leads/sources/", m.LeadSourceChoicesView.as_view(), name="lead-sources"),
    path(
        "leads/insurance-types/",
        m.LeadInsuranceTypeChoicesView.as_view(),
        name="lead-insurance-types",
    ),
    path("leads/assignable-rms/", m.AssignableRmListView.as_view(), name="lead-assignable-rms"),
    path("leads/import/preview/", m.LeadImportPreviewView.as_view(), name="lead-import-preview"),
    path("leads/import/commit/", m.LeadImportCommitView.as_view(), name="lead-import-commit"),
    path("leads/closure-requests/", m.ClosureQueueView.as_view(), name="lead-closure-queue"),
    path("leads/source-analytics/", m.SourceAnalyticsView.as_view(), name="lead-source-analytics"),
    path(
        "leads/<int:pk>/source-journey/", m.SourceJourneyView.as_view(), name="lead-source-journey"
    ),
    path("leads/<int:pk>/", m.LeadDetailView.as_view(), name="lead-detail"),
    path(
        "leads/<int:pk>/closure/decide/",
        m.LeadClosureDecisionView.as_view(),
        name="lead-closure-decide",
    ),
    path("leads/<int:pk>/assign/", m.LeadAssignView.as_view(), name="lead-assign"),
    path("my-leads/", r.MyLeadListView.as_view(), name="my-lead-list"),
    path("my-leads/follow-ups/", r.MyFollowupQueueView.as_view(), name="my-lead-followups"),
    path("my-leads/<int:pk>/", r.MyLeadDetailView.as_view(), name="my-lead-detail"),
    path("my-leads/<int:pk>/calls/", r.MyLeadCallView.as_view(), name="my-lead-call"),
    path(
        "my-leads/<int:pk>/calls/<int:call_id>/void/",
        r.MyLeadCallVoidView.as_view(),
        name="my-lead-call-void",
    ),
    path(
        "my-leads/<int:pk>/closure-request/",
        r.MyLeadClosureRequestView.as_view(),
        name="my-lead-closure",
    ),
]
