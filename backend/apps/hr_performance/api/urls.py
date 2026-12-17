from django.urls import path

from . import views as v

urlpatterns = [
    path("hr-performance/access/", v.AccessView.as_view(), name="hrp-access"),
    path("hr-performance/my/months/", v.MyMonthsView.as_view(), name="hrp-my-months"),
    path(
        "hr-performance/my/months/<int:year>/<int:month>/draft/",
        v.OpenDraftView.as_view(),
        name="hrp-open-draft",
    ),
    path("hr-performance/queue/", v.QueueView.as_view(), name="hrp-queue"),
    path("hr-performance/revisions/<int:pk>/", v.RevisionDetailView.as_view(), name="hrp-revision"),
    path(
        "hr-performance/revisions/<int:pk>/entries/",
        v.EntryCreateView.as_view(),
        name="hrp-entry-create",
    ),
    path(
        "hr-performance/revisions/<int:pk>/evidence/",
        v.EvidenceCreateView.as_view(),
        name="hrp-evidence-create",
    ),
    path("hr-performance/revisions/<int:pk>/submit/", v.SubmitView.as_view(), name="hrp-submit"),
    path(
        "hr-performance/revisions/<int:pk>/withdraw/", v.WithdrawView.as_view(), name="hrp-withdraw"
    ),
    path("hr-performance/revisions/<int:pk>/decide/", v.DecideView.as_view(), name="hrp-decide"),
    path("hr-performance/entries/<int:pk>/", v.EntryDetailView.as_view(), name="hrp-entry"),
    path(
        "hr-performance/entries/<int:pk>/remove/",
        v.EntryRemoveView.as_view(),
        name="hrp-entry-remove",
    ),
    path(
        "hr-performance/evidence/<int:pk>/remove/",
        v.EvidenceRemoveView.as_view(),
        name="hrp-evidence-remove",
    ),
    path(
        "hr-performance/evidence/<int:pk>/download/",
        v.EvidenceDownloadView.as_view(),
        name="hrp-evidence-download",
    ),
]
