from django.urls import path

from . import views as v

urlpatterns = [
    path("portfolio-review-completion/quarters/", v.QuartersView.as_view(), name="prkra-quarters"),
    path("portfolio-review-completion/me/", v.MyQuarterView.as_view(), name="prkra-me"),
    path("portfolio-review-completion/rms/", v.RmSummariesView.as_view(), name="prkra-rms"),
    path(
        "portfolio-review-completion/rms/<int:employee_id>/",
        v.RmQuarterView.as_view(),
        name="prkra-rm-quarter",
    ),
]
