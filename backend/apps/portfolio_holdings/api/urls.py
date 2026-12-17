from django.urls import path

from . import views as v

urlpatterns = [
    # 404 for everyone unless PORTFOLIO_BASELINE_ENABLED is exactly true
    path("clients/<int:pk>/holdings/", v.ClientHoldingsView.as_view(), name="client-holdings"),
]
