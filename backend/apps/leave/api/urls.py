from django.urls import path

from . import entitlement_views as ev
from . import ledger_views as lv
from . import request_views as rv
from . import views as v

urlpatterns = [
    path("leave/types/", v.LeaveTypeListView.as_view(), name="leave-types"),
    path("leave/policies/", v.LeavePolicyListView.as_view(), name="leave-policies"),
    path(
        "leave/policies/resolve/", v.LeavePolicyResolveView.as_view(), name="leave-policy-resolve"
    ),
    path("leave/policies/<int:pk>/", v.LeavePolicyDetailView.as_view(), name="leave-policy"),
    path(
        "leave/policies/<int:pk>/activate/",
        v.LeavePolicyActivateView.as_view(),
        name="leave-policy-activate",
    ),
    path(
        "leave/policies/<int:pk>/end-date/",
        v.LeavePolicyEndDateView.as_view(),
        name="leave-policy-end-date",
    ),
    path(
        "leave/policies/<int:pk>/retire/",
        v.LeavePolicyRetireView.as_view(),
        name="leave-policy-retire",
    ),
    path(
        "leave/policies/<int:pk>/history/",
        v.LeavePolicyHistoryView.as_view(),
        name="leave-policy-history",
    ),
    path("leave/years/", v.LeaveYearListView.as_view(), name="leave-years"),
    path("leave/years/resolve/", v.LeaveYearResolveView.as_view(), name="leave-year-resolve"),
    path("leave/years/<int:pk>/", v.LeaveYearDetailView.as_view(), name="leave-year"),
    path(
        "leave/years/<int:pk>/activate/",
        v.LeaveYearActivateView.as_view(),
        name="leave-year-activate",
    ),
    path(
        "leave/years/<int:pk>/end-date/",
        v.LeaveYearEndDateView.as_view(),
        name="leave-year-end-date",
    ),
    path("leave/years/<int:pk>/retire/", v.LeaveYearRetireView.as_view(), name="leave-year-retire"),
    path(
        "leave/years/<int:pk>/history/", v.LeaveYearHistoryView.as_view(), name="leave-year-history"
    ),
    path("leave/entitlements/", ev.EntitlementListView.as_view(), name="leave-entitlements"),
    path(
        "leave/entitlements/preview/",
        ev.EntitlementPreviewView.as_view(),
        name="leave-entitlement-preview",
    ),
    path(
        "leave/entitlements/employees/",
        ev.EntitlementEmployeesView.as_view(),
        name="leave-entitlement-employees",
    ),
    path("leave/entitlements/mine/", ev.MyEntitlementView.as_view(), name="leave-entitlement-mine"),
    path(
        "leave/entitlements/<int:pk>/", ev.EntitlementDetailView.as_view(), name="leave-entitlement"
    ),
    path(
        "leave/entitlements/<int:pk>/verify/",
        ev.EntitlementVerifyView.as_view(),
        name="leave-entitlement-verify",
    ),
    path(
        "leave/entitlements/<int:pk>/reject/",
        ev.EntitlementRejectView.as_view(),
        name="leave-entitlement-reject",
    ),
    path(
        "leave/entitlements/<int:pk>/correct/",
        ev.EntitlementCorrectView.as_view(),
        name="leave-entitlement-correct",
    ),
    path(
        "leave/entitlements/<int:pk>/revoke/",
        ev.EntitlementRevokeView.as_view(),
        name="leave-entitlement-revoke",
    ),
    path(
        "leave/entitlements/<int:pk>/history/",
        ev.EntitlementHistoryView.as_view(),
        name="leave-entitlement-history",
    ),
    path("leave/balances/", lv.BalanceListView.as_view(), name="leave-balances"),
    path("leave/ledger/", lv.LedgerListView.as_view(), name="leave-ledger"),
    path("leave/ledger/mine/", lv.MyLedgerView.as_view(), name="leave-ledger-mine"),
    path("leave/ledger/<int:pk>/", lv.LedgerDetailView.as_view(), name="leave-ledger-entry"),
    # Leave Phase 4: requests (every route answers 404 while LEAVE_REQUESTS_ENABLED is off)
    path("leave/requests/access/", rv.RequestAccessView.as_view(), name="leave-request-access"),
    path("leave/requests/review/", rv.ReviewQueueView.as_view(), name="leave-request-review"),
    path("leave/requests/all/", rv.AllRequestsView.as_view(), name="leave-request-all"),
    path(
        "leave/requests/settings/",
        rv.ReminderSettingsView.as_view(),
        name="leave-request-settings",
    ),
    path(
        "leave/requests/mine/<int:pk>/",
        rv.MyRequestDetailView.as_view(),
        name="leave-request-mine-detail",
    ),
    path("leave/requests/", rv.RequestListCreateView.as_view(), name="leave-requests"),
    path(
        "leave/requests/<int:pk>/withdraw/",
        rv.RequestWithdrawView.as_view(),
        name="leave-request-withdraw",
    ),
    path(
        "leave/requests/<int:pk>/approve/",
        rv.RequestApproveView.as_view(),
        name="leave-request-approve",
    ),
    path(
        "leave/requests/<int:pk>/reject/",
        rv.RequestRejectView.as_view(),
        name="leave-request-reject",
    ),
    path(
        "leave/requests/<int:pk>/revoke/",
        rv.RequestRevokeView.as_view(),
        name="leave-request-revoke",
    ),
    path(
        "leave/requests/<int:pk>/",
        rv.ReviewRequestDetailView.as_view(),
        name="leave-request-detail",
    ),
    path("leave/escalations/", rv.EscalationListView.as_view(), name="leave-escalations"),
    path(
        "leave/escalations/<int:pk>/resolve/",
        rv.EscalationResolveView.as_view(),
        name="leave-escalation-resolve",
    ),
]
