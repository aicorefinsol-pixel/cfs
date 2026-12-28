from django.urls import path

from . import views

BASE = "operations/employee-activity/all/"
ONE = f"{BASE}<int:pk>/"

urlpatterns = [
    path(BASE, views.StaffOverviewView.as_view(), name="staff-activity"),
    path(ONE, views.StaffDetailView.as_view(), name="staff-activity-detail"),
    path(f"{ONE}kra/", views.StaffKraView.as_view(), name="staff-activity-kra"),
    path(f"{ONE}export/excel/", views.StaffExportView.as_view(), name="staff-activity-export"),
    path(
        f"{ONE}records/<slug:tab>/<slug:view>/",
        views.StaffRecordsView.as_view(),
        name="staff-activity-records",
    ),
]
