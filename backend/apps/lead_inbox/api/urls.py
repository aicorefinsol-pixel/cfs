from django.urls import path

from . import views as v

urlpatterns = [
    path("lead-inbox/summary/", v.UnreadSummaryView.as_view(), name="lead-inbox-summary"),
    path("lead-inbox/dm/<int:pk>/read/", v.MarkDmLeadReadView.as_view(), name="lead-inbox-dm-read"),
    path(
        "lead-inbox/business/<int:pk>/read/",
        v.MarkBusinessLeadReadView.as_view(),
        name="lead-inbox-business-read",
    ),
]
