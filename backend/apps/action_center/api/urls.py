from django.urls import path

from . import views as v

urlpatterns = [
    path(
        "action-center/awaiting-first-call/",
        v.AwaitingFirstCallView.as_view(),
        name="action-center-awaiting-first-call",
    ),
    path("action-center/my-work/", v.MyWorkView.as_view(), name="action-center-my-work"),
    path(
        "action-center/portfolio-updates/",
        v.PortfolioUpdatesView.as_view(),
        name="action-center-portfolio-updates",
    ),
]
