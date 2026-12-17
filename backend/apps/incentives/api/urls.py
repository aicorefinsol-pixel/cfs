from django.urls import path

from . import views as v

urlpatterns = [
    path("incentives/plans/", v.PlanListView.as_view(), name="incentive-plans"),
    path("incentives/plans/<int:pk>/slabs/", v.PlanSlabView.as_view(), name="incentive-plan-slabs"),
    path(
        "incentives/plans/<int:pk>/minimums/",
        v.PlanMinimumView.as_view(),
        name="incentive-plan-minimums",
    ),
    path(
        "incentives/plans/<int:pk>/activate/",
        v.PlanActivateView.as_view(),
        name="incentive-plan-activate",
    ),
    path(
        "incentives/plans/<int:pk>/confirm-values/",
        v.PlanConfirmValuesView.as_view(),
        name="incentive-plan-confirm-values",
    ),
    path(
        "incentives/plans/<int:pk>/new-version/",
        v.PlanNewVersionView.as_view(),
        name="incentive-plan-new-version",
    ),
    path("incentives/slabs/<int:pk>/", v.SlabDetailView.as_view(), name="incentive-slab"),
    path("incentives/minimums/<int:pk>/", v.MinimumDetailView.as_view(), name="incentive-minimum"),
    path(
        "incentives/plans/<int:pk>/retire/",
        v.PlanRetireView.as_view(),
        name="incentive-plan-retire",
    ),
    path("incentives/statements/", v.StatementListView.as_view(), name="incentive-statements"),
    path("incentives/statements/calculate/", v.CalculateView.as_view(), name="incentive-calculate"),
    path(
        "incentives/statements/<int:pk>/approve/", v.ApproveView.as_view(), name="incentive-approve"
    ),
    path("incentives/statements/<int:pk>/hold/", v.HoldView.as_view(), name="incentive-hold"),
    path("incentives/statements/<int:pk>/pay/", v.PayView.as_view(), name="incentive-pay"),
]
