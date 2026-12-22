from django.urls import path

from .views import AuditLogListView, LoginHistoryListView

urlpatterns = [
    path("audit-log/", AuditLogListView.as_view(), name="audit-log"),
    path("login-history/", LoginHistoryListView.as_view(), name="login-history"),
]
