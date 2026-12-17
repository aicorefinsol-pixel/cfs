from django.urls import path

from . import views as v
from . import workflow_views as w

urlpatterns = [
    # 404 for everyone unless PORTFOLIO_BASELINE_ENABLED is exactly true
    path(
        "portfolio-products/access/",
        v.ProductAccessView.as_view(),
        name="portfolio-product-access",
    ),
    path("portfolio-products/", v.ProductListCreateView.as_view(), name="portfolio-products"),
    path(
        "portfolio-products/<int:pk>/",
        v.ProductDetailView.as_view(),
        name="portfolio-product-detail",
    ),
    path(
        "portfolio-products/<int:pk>/deactivate/",
        v.ProductDeactivateView.as_view(),
        name="portfolio-product-deactivate",
    ),
    path(
        "portfolio-products/<int:pk>/reactivate/",
        v.ProductReactivateView.as_view(),
        name="portfolio-product-reactivate",
    ),
    path(
        "portfolio-products/<int:pk>/history/",
        v.ProductHistoryView.as_view(),
        name="portfolio-product-history",
    ),
    # Package 3: the product-change workflow (404 unless BOTH Portfolio flags are on)
    path("portfolio-reviews/access/", w.AccessView.as_view(), name="pc-access"),
    path("portfolio-reviews/products/", w.ProductSearchView.as_view(), name="pc-products"),
    path("portfolio-reviews/categories/", w.CategoryListView.as_view(), name="pc-categories"),
    path("portfolio-reviews/<int:pk>/changes/", w.ChangesView.as_view(), name="pc-changes"),
    path("portfolio-reviews/<int:pk>/changes/draft/", w.DraftView.as_view(), name="pc-draft"),
    path("portfolio-reviews/<int:pk>/changes/submit/", w.SubmitView.as_view(), name="pc-submit"),
    path("portfolio-reviews/<int:pk>/changes/revise/", w.ReviseView.as_view(), name="pc-revise"),
    path("portfolio-reviews/<int:pk>/accept-all/", w.AcceptAllView.as_view(), name="pc-accept-all"),
    path("portfolio-reviews/<int:pk>/reject-all/", w.RejectAllView.as_view(), name="pc-reject-all"),
    path("portfolio-tasks/", w.TaskListView.as_view(), name="pc-tasks"),
    path("portfolio-tasks/<int:pk>/", w.TaskDetailView.as_view(), name="pc-task"),
    path("portfolio-tasks/<int:pk>/execute/", w.TaskExecuteView.as_view(), name="pc-execute"),
    path(
        "portfolio-tasks/<int:pk>/mandate-tasks/",
        w.MandateTaskCreateView.as_view(),
        name="pc-mandate-create",
    ),
    path(
        "portfolio-mandate-tasks/<int:pk>/send/",
        w.MandateStageView.as_view(stage="send"),
        name="pc-mandate-send",
    ),
    path(
        "portfolio-mandate-tasks/<int:pk>/register/",
        w.MandateStageView.as_view(stage="register"),
        name="pc-mandate-register",
    ),
    path(
        "portfolio-mandate-tasks/<int:pk>/activate/",
        w.MandateStageView.as_view(stage="activate"),
        name="pc-mandate-activate",
    ),
    path("portfolio-execution-reviews/", w.ExecutionReviewListView.as_view(), name="pc-reviews"),
    path(
        "portfolio-execution-reviews/<int:pk>/decide/",
        w.ExecutionReviewDecideView.as_view(),
        name="pc-review-decide",
    ),
    path("portfolio-reviews/<int:pk>/changes/retry/", w.RetryView.as_view(), name="pc-retry"),
    path(
        "portfolio-tasks/<int:pk>/cancellation-requests/",
        w.CancellationRequestCreateView.as_view(),
        name="pc-cancel-request",
    ),
    path("portfolio-tasks/<int:pk>/retry/", w.TaskRetryView.as_view(), name="pc-task-retry"),
    path("portfolio-cancellations/", w.CancellationListView.as_view(), name="pc-cancellations"),
    path(
        "portfolio-cancellations/<int:pk>/decide/",
        w.CancellationDecideView.as_view(),
        name="pc-cancel-decide",
    ),
    path("portfolio-escalations/", w.EscalationListView.as_view(), name="pc-escalations"),
    path(
        "portfolio-escalations/<int:pk>/resolve/",
        w.EscalationResolveView.as_view(),
        name="pc-escalation-resolve",
    ),
]
