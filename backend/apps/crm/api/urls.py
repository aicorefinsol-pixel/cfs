from django.urls import path

from . import activity_views as av
from . import intake_views as iv
from . import pipeline_views as pv
from . import schedule_views as sv
from . import views as v

urlpatterns = [
    path("crm/options/", v.OptionsView.as_view(), name="crm-options"),
    path(
        "crm/options/categories/", v.CategoryAdminListView.as_view(), name="crm-option-categories"
    ),
    path(
        "crm/options/categories/<int:pk>/",
        v.CategoryAdminDetailView.as_view(),
        name="crm-option-category",
    ),
    path(
        "crm/options/activity-kinds/",
        v.ActivityKindAdminListView.as_view(),
        name="crm-option-activity-kinds",
    ),
    path(
        "crm/options/activity-kinds/<int:pk>/",
        v.ActivityKindAdminDetailView.as_view(),
        name="crm-option-activity-kind",
    ),
    path("crm/activities/", v.ActivityListView.as_view(), name="crm-activities"),
    path("crm/opportunities/", v.OpportunityListView.as_view(), name="crm-opportunities"),
    path(
        "crm/opportunities/<int:pk>/close/",
        v.OpportunityCloseView.as_view(),
        name="crm-opportunity-close",
    ),
    path("crm/pipeline/", pv.PipelineListView.as_view(), name="crm-pipeline"),
    path("crm/pipeline/interested/", pv.InterestedView.as_view(), name="crm-pipeline-interested"),
    path("crm/pipeline/open-client/", pv.ClientOpenView.as_view(), name="crm-pipeline-open-client"),
    path("crm/pipeline/<int:pk>/", pv.PipelineDetailView.as_view(), name="crm-pipeline-detail"),
    path(
        "crm/pipeline/<int:pk>/not-interested/",
        pv.NotInterestedView.as_view(),
        name="crm-pipeline-not-interested",
    ),
    path(
        "crm/pipeline/<int:pk>/close/", pv.CloseClientItemView.as_view(), name="crm-pipeline-close"
    ),
    path(
        "crm/pipeline/<int:pk>/goal-planning/",
        pv.GoalPlanningView.as_view(),
        name="crm-pipeline-goal-planning",
    ),
    path("crm/pipeline/<int:pk>/proposals/", pv.ProposeView.as_view(), name="crm-pipeline-propose"),
    path(
        "crm/pipeline/<int:pk>/followup/", pv.FollowupView.as_view(), name="crm-pipeline-followup"
    ),
    path("crm/pipeline/<int:pk>/call/", pv.CallView.as_view(), name="crm-pipeline-call"),
    path(
        "crm/pipeline/<int:pk>/scoring/",
        pv.PipelineScoringView.as_view(),
        name="crm-pipeline-scoring",
    ),
    # 19 Dec 2026: Meeting Follow-up (book, held, did not happen -> reschedule).
    path(
        "crm/pipeline/<int:pk>/meetings/", pv.MeetingBookView.as_view(), name="crm-pipeline-meeting"
    ),
    path(
        "crm/pipeline/<int:pk>/meetings/<int:appointment_id>/held/",
        pv.MeetingHeldView.as_view(),
        name="crm-pipeline-meeting-held",
    ),
    path(
        "crm/pipeline/<int:pk>/meetings/<int:appointment_id>/not-held/",
        pv.MeetingNotHeldView.as_view(),
        name="crm-pipeline-meeting-not-held",
    ),
    path(
        "crm/pipeline/proposals/<int:pk>/response/",
        pv.ProposalResponseView.as_view(),
        name="crm-pipeline-response",
    ),
    path("crm/iaps/", v.IapListView.as_view(), name="crm-iaps"),
    # P3/P4 (27 Oct 2026): My Schedule - appointments and scheduled IAP sessions (own only).
    path("my-schedule/", sv.MyScheduleView.as_view(), name="my-schedule"),
    path("crm/appointments/", sv.AppointmentListView.as_view(), name="crm-appointments"),
    path("crm/appointments/<int:pk>/", sv.AppointmentDetailView.as_view(), name="crm-appointment"),
    path(
        "crm/appointments/<int:pk>/reschedule/",
        sv.AppointmentRescheduleView.as_view(),
        name="crm-appointment-reschedule",
    ),
    path(
        "crm/appointments/<int:pk>/cancel/",
        sv.AppointmentCancelView.as_view(),
        name="crm-appointment-cancel",
    ),
    path(
        "crm/appointments/<int:pk>/complete/",
        sv.AppointmentCompleteView.as_view(),
        name="crm-appointment-complete",
    ),
    path("crm/iap-schedule/", sv.IapScheduleListView.as_view(), name="crm-iap-schedule"),
    path(
        "crm/iaps/<int:pk>/schedule/",
        sv.IapScheduleCreateView.as_view(),
        name="crm-iap-schedule-create",
    ),
    path(
        "crm/iap-schedule/<int:pk>/reschedule/",
        sv.IapScheduleRescheduleView.as_view(),
        name="crm-iap-schedule-reschedule",
    ),
    path(
        "crm/iap-schedule/<int:pk>/cancel/",
        sv.IapScheduleCancelView.as_view(),
        name="crm-iap-schedule-cancel",
    ),
    path(
        "crm/iap-schedule/<int:pk>/file/",
        sv.IapScheduleFileView.as_view(),
        name="crm-iap-schedule-file",
    ),
    path(
        "crm/iap-schedule/<int:pk>/handover/",
        sv.IapHandoverSubmitView.as_view(),
        name="crm-iap-handover-submit",
    ),
    path(
        "crm/iap-handovers/<int:pk>/file/",
        sv.IapHandoverFileView.as_view(),
        name="crm-iap-handover-file",
    ),
    path(
        "crm/iap-tasks/<int:task_id>/handover/",
        sv.IapTaskHandoverView.as_view(),
        name="crm-iap-task-handover",
    ),
    path(
        "crm/iap-tasks/<int:task_id>/attendance-sheet/",
        sv.IapTaskAttendanceSheetView.as_view(),
        name="crm-iap-task-sheet",
    ),
    path(
        "crm/iap-schedule/<int:pk>/link/",
        sv.IapScheduleLinkView.as_view(),
        name="crm-iap-schedule-link",
    ),
    path("crm/iaps/<int:pk>/step/", v.IapStepView.as_view(), name="crm-iap-step"),
    path("crm/iaps/<int:pk>/sessions/", v.IapSessionView.as_view(), name="crm-iap-sessions"),
    path("crm/iap-sessions/review/", v.IapReviewQueueView.as_view(), name="crm-iap-review"),
    path(
        "crm/iap-sessions/<int:pk>/decide/",
        v.IapSessionDecideView.as_view(),
        name="crm-iap-session-decide",
    ),
    path("crm/transactions/", v.TransactionListView.as_view(), name="crm-transactions"),
    path("crm/flows/", v.FlowReportView.as_view(), name="crm-flows"),
    path(
        "crm/transactions/<int:pk>/decide/",
        v.TransactionDecideView.as_view(),
        name="crm-transaction-decide",
    ),
    path(
        "crm/transactions/<int:pk>/reversal/",
        v.TransactionReverseView.as_view(),
        name="crm-transaction-reverse",
    ),
    path(
        "crm/transactions/<int:pk>/commission/",
        v.TransactionCommissionView.as_view(),
        name="crm-transaction-commission",
    ),
    # Deferred-check intake (Digital Marketing holders' submissions and their review).
    path(
        "crm/transaction-intakes/mine/",
        iv.MyIntakeListView.as_view(),
        name="crm-intake-mine",
    ),
    path(
        "crm/transaction-intakes/review/",
        iv.IntakeReviewListView.as_view(),
        name="crm-intake-review",
    ),
    path(
        "crm/transaction-intakes/staffing/",
        iv.IntakeStaffingView.as_view(),
        name="crm-intake-staffing",
    ),
    path(
        "crm/transaction-intakes/<uuid:pk>/decide/",
        iv.IntakeDecideView.as_view(),
        name="crm-intake-decide",
    ),
    path("crm/dashboard/me/", v.MyDashboardView.as_view(), name="crm-my-dashboard"),
    path("crm/dashboard/me/day/", v.MyDayDashboardView.as_view(), name="crm-my-day-dashboard"),
    path("crm/dashboard/rms/", v.RmOverviewView.as_view(), name="crm-rm-overview"),
    # Existing RM-only Employee Activity views (shared helpers are also used by all departments).
    path(
        "operations/employee-activity/",
        av.EmployeeActivityOverviewView.as_view(),
        name="employee-activity",
    ),
    path(
        "operations/employee-activity/<int:pk>/",
        av.EmployeeActivityDetailView.as_view(),
        name="employee-activity-detail",
    ),
    path(
        "operations/employee-activity/<int:pk>/calls/",
        av.EmployeeActivityCallsView.as_view(),
        name="employee-activity-calls",
    ),
    path(
        "operations/employee-activity/<int:pk>/meetings/",
        av.EmployeeActivityMeetingsView.as_view(),
        name="employee-activity-meetings",
    ),
    path(
        "operations/employee-activity/<int:pk>/follow-ups/",
        av.EmployeeActivityFollowUpsView.as_view(),
        name="employee-activity-follow-ups",
    ),
    path(
        "operations/employee-activity/<int:pk>/pipeline/",
        av.EmployeeActivityPipelineView.as_view(),
        name="employee-activity-pipeline",
    ),
    path(
        "operations/employee-activity/<int:pk>/clients/",
        av.EmployeeActivityClientsView.as_view(),
        name="employee-activity-clients",
    ),
    path(
        "operations/employee-activity/<int:pk>/reviews/",
        av.EmployeeActivityReviewsView.as_view(),
        name="employee-activity-reviews",
    ),
    path(
        "operations/employee-activity/<int:pk>/export/excel/",
        av.EmployeeActivityExportView.as_view(),
        name="employee-activity-export",
    ),
]
