from django.urls import path

from . import views as v

urlpatterns = [
    path("hr-iap/access/", v.AccessView.as_view(), name="hriap-access"),
    path("hr-iap/prospects/", v.ProspectListView.as_view(), name="hriap-prospects"),
    path("hr-iap/prospects/<int:pk>/", v.ProspectDetailView.as_view(), name="hriap-prospect"),
    path("hr-iap/prospects/<int:pk>/calls/", v.CallView.as_view(), name="hriap-call"),
    path(
        "hr-iap/prospects/<int:pk>/reschedule-followup/",
        v.RescheduleFollowupView.as_view(),
        name="hriap-fu",
    ),
    path("hr-iap/followups/", v.FollowupQueueView.as_view(), name="hriap-followups"),
    path("hr-iap/events/", v.EventListView.as_view(), name="hriap-events"),
    path("hr-iap/events/<int:pk>/", v.EventDetailView.as_view(), name="hriap-event"),
    path("hr-iap/events/<int:pk>/confirm-date/", v.ConfirmDateView.as_view(), name="hriap-confirm"),
    path(
        "hr-iap/events/<int:pk>/reschedule/",
        v.RescheduleEventView.as_view(),
        name="hriap-reschedule",
    ),
    path("hr-iap/events/<int:pk>/cancel/", v.CancelEventView.as_view(), name="hriap-cancel"),
    path("hr-iap/events/<int:pk>/session/", v.SessionView.as_view(), name="hriap-session"),
    path("hr-iap/events/<int:pk>/evidence/", v.EvidenceUploadView.as_view(), name="hriap-evidence"),
    path("hr-iap/events/<int:pk>/submit/", v.SubmitView.as_view(), name="hriap-submit"),
    path("hr-iap/events/<int:pk>/accept/", v.AcceptView.as_view(), name="hriap-accept"),
    path("hr-iap/events/<int:pk>/complete/", v.CompleteView.as_view(), name="hriap-complete"),
    path(
        "hr-iap/events/<int:pk>/rotation/preview/",
        v.RotationPreviewView.as_view(),
        name="hriap-preview",
    ),
    path(
        "hr-iap/events/<int:pk>/rotation/commit/",
        v.RotationCommitView.as_view(),
        name="hriap-commit",
    ),
    path("hr-iap/events/<int:pk>/rotation/", v.RotationResultView.as_view(), name="hriap-rotation"),
    path(
        "hr-iap/evidence/<int:pk>/download/",
        v.EvidenceDownloadView.as_view(),
        name="hriap-download",
    ),
    path("hr-iap/dm/handovers/", v.DmHandoverListView.as_view(), name="hriap-dm-handovers"),
    path("hr-iap/dm/schedule/", v.DmScheduleView.as_view(), name="hriap-dm-schedule"),
    path("hr-iap/dm/rms/", v.DmRmListView.as_view(), name="hriap-dm-rms"),
    path("hr-iap/settings/", v.SettingsView.as_view(), name="hriap-settings"),
]
